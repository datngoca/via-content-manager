"""Repository for managing Facebook Via accounts."""

from __future__ import annotations

from typing import Any, Optional

from app.database import Database
from app.utils import utc_now_iso

VALID_VIA_STATUSES = ("active", "checkpoint", "disabled")


class ViaRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_vias(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                v.*,
                COUNT(p.id) AS total_pages,
                SUM(CASE WHEN p.status = 'active' THEN 1 ELSE 0 END) AS active_pages
            FROM vias v
            LEFT JOIN pages p ON p.via_id = v.id
            WHERE 1=1
        """
        params: list[Any] = []
        if status and status in VALID_VIA_STATUSES:
            query += " AND v.status = ?"
            params.append(status)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (v.name LIKE ? OR v.uid LIKE ? OR v.proxy LIKE ? OR v.notes LIKE ?)"
            params.extend([like, like, like, like])
        query += " GROUP BY v.id ORDER BY v.id DESC"

        with self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def get_by_id(self, via_id: int) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    v.*,
                    COUNT(p.id) AS total_pages,
                    SUM(CASE WHEN p.status = 'active' THEN 1 ELSE 0 END) AS active_pages
                FROM vias v
                LEFT JOIN pages p ON p.via_id = v.id
                WHERE v.id = ?
                GROUP BY v.id
                """,
                (via_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_by_id_or_name(self, identifier: str) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            if identifier.isdigit():
                row = conn.execute("SELECT * FROM vias WHERE id = ?", (int(identifier),)).fetchone()
                if row:
                    return dict(row)
            row = conn.execute("SELECT * FROM vias WHERE name = ?", (identifier,)).fetchone()
            return dict(row) if row else None

    def create(
        self,
        name: str,
        uid: str = "",
        n8n_credential_id: str = "",
        proxy: str = "",
        status: str = "active",
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        status = status if status in VALID_VIA_STATUSES else "active"
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO vias (name, uid, n8n_credential_id, proxy, status, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name.strip(),
                    uid.strip(),
                    n8n_credential_id.strip(),
                    proxy.strip(),
                    status,
                    notes.strip(),
                    now,
                    now,
                ),
            )
            via_id = int(cur.lastrowid)
        return self.get_by_id(via_id) or {}

    def update(
        self,
        via_id: int,
        name: str,
        uid: str = "",
        n8n_credential_id: str = "",
        proxy: str = "",
        status: str = "active",
        notes: str = "",
    ) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        status = status if status in VALID_VIA_STATUSES else "active"
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE vias
                SET name = ?, uid = ?, n8n_credential_id = ?, proxy = ?, status = ?, notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name.strip(),
                    uid.strip(),
                    n8n_credential_id.strip(),
                    proxy.strip(),
                    status,
                    notes.strip(),
                    now,
                    via_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(via_id)

    def update_status(
        self,
        via_id: int,
        status: str,
        notes: Optional[str] = None,
        append_note: bool = False,
    ) -> Optional[dict[str, Any]]:
        if status not in VALID_VIA_STATUSES:
            raise ValueError(f"Invalid via status: {status}")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT notes FROM vias WHERE id = ?", (via_id,)).fetchone()
            if not existing:
                return None
            new_notes = existing["notes"]
            if notes is not None:
                clean_note = notes.strip()
                if append_note and new_notes and clean_note:
                    new_notes = f"{new_notes}\n[{now}] {clean_note}"
                elif clean_note:
                    new_notes = f"[{now}] {clean_note}" if append_note else clean_note

            conn.execute(
                "UPDATE vias SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
                (status, new_notes, now, via_id),
            )
        return self.get_by_id(via_id)

    def delete(self, via_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM vias WHERE id = ?", (via_id,))
            return cur.rowcount > 0

    def stats(self) -> dict[str, int]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0) AS active,
                    COALESCE(SUM(CASE WHEN status = 'checkpoint' THEN 1 ELSE 0 END), 0) AS checkpoint,
                    COALESCE(SUM(CASE WHEN status = 'disabled' THEN 1 ELSE 0 END), 0) AS disabled
                FROM vias
                """
            ).fetchone()
            return dict(row) if row else {"total": 0, "active": 0, "checkpoint": 0, "disabled": 0}
