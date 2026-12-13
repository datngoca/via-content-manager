"""Repository for managing Content Groups (campaigns)."""

from __future__ import annotations

from typing import Any, Optional

from app.database import Database
from app.utils import slugify, utc_now_iso


class GroupRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_groups(self) -> list[dict[str, Any]]:
        query = """
            SELECT
                g.*,
                (SELECT COUNT(*) FROM pages p WHERE p.group_id = g.id) AS total_pages,
                (SELECT COUNT(*) FROM pages p WHERE p.group_id = g.id AND p.status = 'active') AS active_pages,
                (SELECT COUNT(*) FROM contents c WHERE c.group_id = g.id AND c.status = 'scheduled') AS scheduled_contents,
                (SELECT COUNT(*) FROM contents c WHERE c.group_id = g.id AND c.status = 'posted') AS posted_contents,
                (SELECT COUNT(*) FROM contents c WHERE c.group_id = g.id AND c.status = 'error') AS error_contents,
                (SELECT COUNT(*) FROM contents c WHERE c.group_id = g.id) AS total_contents
            FROM groups g
            ORDER BY g.id ASC
        """
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def get_by_id(self, group_id: int) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM groups WHERE id = ?", (group_id,)).fetchone()
            return dict(row) if row else None

    def get_by_slug(self, slug: str) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM groups WHERE slug = ?", (slug.strip(),)).fetchone()
            return dict(row) if row else None

    def create(self, name: str, slug: str = "", description: str = "") -> dict[str, Any]:
        clean_name = name.strip()
        clean_slug = slugify(slug.strip() if slug.strip() else clean_name)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO groups (name, slug, description, created_at) VALUES (?, ?, ?, ?)",
                (clean_name, clean_slug, description.strip(), now),
            )
            group_id = int(cur.lastrowid)
        return self.get_by_id(group_id) or {}

    def update(self, group_id: int, name: str, slug: str = "", description: str = "") -> Optional[dict[str, Any]]:
        clean_name = name.strip()
        clean_slug = slugify(slug.strip() if slug.strip() else clean_name)
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE groups SET name = ?, slug = ?, description = ? WHERE id = ?",
                (clean_name, clean_slug, description.strip(), group_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(group_id)

    def delete(self, group_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM groups WHERE id = ?", (group_id,))
            return cur.rowcount > 0
