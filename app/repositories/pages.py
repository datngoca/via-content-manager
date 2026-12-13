"""Repository for managing Facebook Fanpages."""

from __future__ import annotations

import sqlite3
from typing import Any, Optional

from app.database import Database
from app.utils import utc_now_iso

VALID_PAGE_STATUSES = ("active", "paused", "die")


class PageRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_pages(
        self,
        via_id: Optional[int] = None,
        via_name: Optional[str] = None,
        group_id: Optional[int] = None,
        group_slug: Optional[str] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
        only_active_via: bool = False,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                p.*,
                v.name AS via_name,
                v.uid AS via_uid,
                v.n8n_credential_id AS n8n_credential_id,
                v.proxy AS proxy,
                v.status AS via_status,
                g.name AS group_name,
                g.slug AS group_slug
            FROM pages p
            LEFT JOIN vias v ON v.id = p.via_id
            LEFT JOIN groups g ON g.id = p.group_id
            WHERE 1=1
        """
        params: list[Any] = []
        if via_id is not None:
            query += " AND p.via_id = ?"
            params.append(via_id)
        if via_name:
            if via_name.isdigit():
                query += " AND (v.name = ? OR v.id = ?)"
                params.extend([via_name.strip(), int(via_name)])
            else:
                query += " AND v.name = ?"
                params.append(via_name.strip())
        if group_id is not None:
            query += " AND p.group_id = ?"
            params.append(group_id)
        if group_slug:
            if group_slug.isdigit():
                query += " AND (g.slug = ? OR g.id = ?)"
                params.extend([group_slug.strip(), int(group_slug)])
            else:
                query += " AND g.slug = ?"
                params.append(group_slug.strip())
        if status and status in VALID_PAGE_STATUSES:
            query += " AND p.status = ?"
            params.append(status)
        if only_active_via:
            query += " AND (p.via_id IS NULL OR v.status = 'active')"
        if search:
            like = f"%{search.strip()}%"
            query += " AND (p.page_name LIKE ? OR p.page_id LIKE ? OR p.notes LIKE ?)"
            params.extend([like, like, like])

        query += " ORDER BY p.id DESC"
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def get_by_id(self, page_pk: int) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    p.*,
                    v.name AS via_name,
                    v.uid AS via_uid,
                    v.n8n_credential_id AS n8n_credential_id,
                    v.proxy AS proxy,
                    v.status AS via_status,
                    g.name AS group_name,
                    g.slug AS group_slug
                FROM pages p
                LEFT JOIN vias v ON v.id = p.via_id
                LEFT JOIN groups g ON g.id = p.group_id
                WHERE p.id = ?
                """,
                (page_pk,),
            ).fetchone()
            return dict(row) if row else None

    def create(
        self,
        page_name: str,
        page_id: str,
        via_id: Optional[int] = None,
        group_id: Optional[int] = None,
        status: str = "active",
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        status = status if status in VALID_PAGE_STATUSES else "active"
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO pages (page_name, page_id, via_id, group_id, status, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (page_name.strip(), page_id.strip(), via_id, group_id, status, notes.strip(), now),
            )
            pk = int(cur.lastrowid)
        return self.get_by_id(pk) or {}

    def update(
        self,
        page_pk: int,
        page_name: str,
        page_id: str,
        via_id: Optional[int] = None,
        group_id: Optional[int] = None,
        status: str = "active",
        notes: str = "",
    ) -> Optional[dict[str, Any]]:
        status = status if status in VALID_PAGE_STATUSES else "active"
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE pages
                SET page_name = ?, page_id = ?, via_id = ?, group_id = ?, status = ?, notes = ?
                WHERE id = ?
                """,
                (page_name.strip(), page_id.strip(), via_id, group_id, status, notes.strip(), page_pk),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(page_pk)

    def toggle_active_paused(self, page_pk: int) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT status FROM pages WHERE id = ?", (page_pk,)).fetchone()
            if not row:
                return None
            new_status = "paused" if row["status"] == "active" else "active"
            conn.execute("UPDATE pages SET status = ? WHERE id = ?", (new_status, page_pk))
        return self.get_by_id(page_pk)

    def update_status(self, page_pk: int, status: str) -> Optional[dict[str, Any]]:
        if status not in VALID_PAGE_STATUSES:
            raise ValueError(f"Invalid page status: {status}")
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE pages SET status = ? WHERE id = ?", (status, page_pk))
            if cur.rowcount == 0:
                return None
        return self.get_by_id(page_pk)

    def transfer_via(self, page_pk: int, target_via_id: Optional[int]) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE pages SET via_id = ? WHERE id = ?", (target_via_id, page_pk))
            if cur.rowcount == 0:
                return None
        return self.get_by_id(page_pk)

    def bulk_import(
        self,
        pairs: list[tuple[str, str]],
        via_id: Optional[int] = None,
        group_id: Optional[int] = None,
        status: str = "active",
        update_existing: bool = False,
    ) -> dict[str, int]:
        now = utc_now_iso()
        status = status if status in VALID_PAGE_STATUSES else "active"
        inserted = 0
        updated = 0
        skipped = 0
        with self.db.transaction() as conn:
            for page_name, fb_page_id in pairs:
                try:
                    conn.execute(
                        """
                        INSERT INTO pages (page_name, page_id, via_id, group_id, status, notes, created_at)
                        VALUES (?, ?, ?, ?, ?, '', ?)
                        """,
                        (page_name.strip(), fb_page_id.strip(), via_id, group_id, status, now),
                    )
                    inserted += 1
                except sqlite3.IntegrityError:
                    if update_existing:
                        conn.execute(
                            """
                            UPDATE pages
                            SET page_name = ?, via_id = ?, group_id = ?, status = ?
                            WHERE page_id = ?
                            """,
                            (page_name.strip(), via_id, group_id, status, fb_page_id.strip()),
                        )
                        updated += 1
                    else:
                        skipped += 1
        return {"inserted": inserted, "updated": updated, "skipped": skipped}

    def delete(self, page_pk: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM pages WHERE id = ?", (page_pk,))
            return cur.rowcount > 0

    def stats(self) -> dict[str, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0) AS active,
                    COALESCE(SUM(CASE WHEN status = 'paused' THEN 1 ELSE 0 END), 0) AS paused,
                    COALESCE(SUM(CASE WHEN status = 'die' THEN 1 ELSE 0 END), 0) AS die
                FROM pages
                """
            ).fetchone()
            return dict(row) if row else {"total": 0, "active": 0, "paused": 0, "die": 0}
