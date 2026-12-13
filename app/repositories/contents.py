"""Repository for Content Plan and Publish Logs."""

from __future__ import annotations

from typing import Any, Optional

from app.database import Database
from app.utils import (
    extract_tiktok_video_id,
    split_product_links,
    today_utc_bounds,
    utc_now_iso,
)

VALID_CONTENT_STATUSES = ("scheduled", "processing", "posted", "error")


class ContentRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_contents(
        self,
        group_id: Optional[int] = None,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                c.*,
                g.name AS group_name,
                g.slug AS group_slug,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id) AS total_logs,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'success') AS success_logs,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'failed') AS failed_logs
            FROM contents c
            JOIN groups g ON g.id = c.group_id
            WHERE 1=1
        """
        params: list[Any] = []
        if group_id is not None:
            query += " AND c.group_id = ?"
            params.append(group_id)
        if status and status in VALID_CONTENT_STATUSES:
            query += " AND c.status = ?"
            params.append(status)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (c.caption LIKE ? OR c.video_url LIKE ? OR c.video_id LIKE ? OR c.status_detail LIKE ?)"
            params.extend([like, like, like, like])
        query += " ORDER BY c.id DESC LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(query, params).fetchall()]
            for row in rows:
                row["product_links_list"] = split_product_links(row.get("product_links", ""))
            return rows

    def get_by_id(self, content_id: int) -> Optional[dict[str, Any]]:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    c.*,
                    g.name AS group_name,
                    g.slug AS group_slug,
                    (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id) AS total_logs,
                    (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'success') AS success_logs,
                    (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'failed') AS failed_logs
                FROM contents c
                JOIN groups g ON g.id = c.group_id
                WHERE c.id = ?
                """,
                (content_id,),
            ).fetchone()
            if not row:
                return None
            data = dict(row)
            data["product_links_list"] = split_product_links(data.get("product_links", ""))
            return data

    def create(
        self,
        group_id: int,
        caption: str,
        video_url: str,
        product_links: str = "",
        status: str = "scheduled",
        scheduled_at: Optional[str] = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        status = status if status in VALID_CONTENT_STATUSES else "scheduled"
        video_id = extract_tiktok_video_id(video_url)
        sched = scheduled_at.strip() if scheduled_at and scheduled_at.strip() else None

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO contents (
                    group_id, caption, video_url, video_id, product_links,
                    status, scheduled_at, posted_at, status_detail, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, NULL, '', ?)
                """,
                (
                    group_id,
                    caption.strip(),
                    video_url.strip(),
                    video_id,
                    product_links.strip(),
                    status,
                    sched,
                    now,
                ),
            )
            cid = int(cur.lastrowid)
        return self.get_by_id(cid) or {}

    def update(
        self,
        content_id: int,
        group_id: int,
        caption: str,
        video_url: str,
        product_links: str = "",
        status: str = "scheduled",
        scheduled_at: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        status = status if status in VALID_CONTENT_STATUSES else "scheduled"
        video_id = extract_tiktok_video_id(video_url)
        sched = scheduled_at.strip() if scheduled_at and scheduled_at.strip() else None

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE contents
                SET group_id = ?, caption = ?, video_url = ?, video_id = ?,
                    product_links = ?, status = ?, scheduled_at = ?
                WHERE id = ?
                """,
                (
                    group_id,
                    caption.strip(),
                    video_url.strip(),
                    video_id,
                    product_links.strip(),
                    status,
                    sched,
                    content_id,
                ),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(content_id)

    def reset_to_scheduled(self, content_id: int) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE contents
                SET status = 'scheduled', status_detail = '', posted_at = NULL
                WHERE id = ?
                """,
                (content_id,),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(content_id)

    def bulk_insert_csv(self, group_id: int, rows: list[dict[str, str]]) -> int:
        now = utc_now_iso()
        inserted = 0
        with self.db.transaction() as conn:
            for row in rows:
                sched = row.get("scheduled_at") or None
                conn.execute(
                    """
                    INSERT INTO contents (
                        group_id, caption, video_url, video_id, product_links,
                        status, scheduled_at, posted_at, status_detail, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, NULL, '', ?)
                    """,
                    (
                        group_id,
                        row.get("caption", ""),
                        row.get("video_url", ""),
                        row.get("video_id", "") or extract_tiktok_video_id(row.get("video_url", "")),
                        row.get("product_links", ""),
                        row.get("status", "scheduled"),
                        sched,
                        now,
                    ),
                )
                inserted += 1
        return inserted

    def delete(self, content_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM contents WHERE id = ?", (content_id,))
            return cur.rowcount > 0

    def get_publish_logs(self, content_id: int) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    pl.*,
                    p.page_name AS page_name,
                    COALESCE(p.page_id, pl.fb_page_id) AS resolved_fb_page_id,
                    v.name AS via_name
                FROM publish_logs pl
                LEFT JOIN pages p ON p.id = pl.page_id
                LEFT JOIN vias v ON v.id = p.via_id
                WHERE pl.content_id = ?
                ORDER BY pl.id DESC
                """,
                (content_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def fetch_next_content_for_n8n(
        self,
        group_slug: str,
        limit: int = 1,
        lock: bool = True,
        ignore_schedule: bool = False,
    ) -> Optional[dict[str, Any]]:
        """
        Atomically fetch next scheduled content(s) for a group + active pages in that group.
        When lock=True, marks selected contents as 'processing' inside BEGIN IMMEDIATE.
        """
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            group_row = conn.execute(
                "SELECT id, name, slug FROM groups WHERE slug = ?",
                (group_slug.strip(),),
            ).fetchone()
            if not group_row:
                return None

            group_id = group_row["id"]
            if ignore_schedule:
                content_rows = conn.execute(
                    """
                    SELECT * FROM contents
                    WHERE group_id = ? AND status = 'scheduled'
                    ORDER BY CASE WHEN scheduled_at IS NULL THEN 1 ELSE 0 END, scheduled_at ASC, id ASC
                    LIMIT ?
                    """,
                    (group_id, limit),
                ).fetchall()
            else:
                content_rows = conn.execute(
                    """
                    SELECT * FROM contents
                    WHERE group_id = ?
                      AND status = 'scheduled'
                      AND (scheduled_at IS NULL OR scheduled_at = '' OR scheduled_at <= ?)
                    ORDER BY CASE WHEN scheduled_at IS NULL THEN 1 ELSE 0 END, scheduled_at ASC, id ASC
                    LIMIT ?
                    """,
                    (group_id, now, limit),
                ).fetchall()

            items: list[dict[str, Any]] = []
            for row in content_rows:
                item = dict(row)
                if lock:
                    conn.execute(
                        "UPDATE contents SET status = 'processing' WHERE id = ?",
                        (item["id"],),
                    )
                    item["status"] = "processing"
                items.append(
                    {
                        "id": item["id"],
                        "group_id": item["group_id"],
                        "caption": item["caption"],
                        "video_url": item["video_url"],
                        "video_id": item["video_id"],
                        "product_links_raw": item["product_links"],
                        "product_links": split_product_links(item["product_links"]),
                        "status": item["status"],
                        "scheduled_at": item["scheduled_at"],
                    }
                )

            page_rows = conn.execute(
                """
                SELECT
                    p.id,
                    p.page_id,
                    p.page_name,
                    p.status,
                    p.via_id,
                    COALESCE(v.name, '') AS via_name,
                    COALESCE(v.uid, '') AS via_uid,
                    COALESCE(v.n8n_credential_id, '') AS n8n_credential_id,
                    COALESCE(v.proxy, '') AS proxy
                FROM pages p
                LEFT JOIN vias v ON v.id = p.via_id
                WHERE p.group_id = ?
                  AND p.status = 'active'
                  AND (p.via_id IS NULL OR v.status = 'active')
                ORDER BY p.id ASC
                """,
                (group_id,),
            ).fetchall()

            return {
                "group": dict(group_row),
                "locked": lock,
                "count": len(items),
                "item": items[0] if items else None,
                "items": items,
                "pages": [dict(p) for p in page_rows],
            }

    def record_publish_result(
        self,
        content_id: int,
        status: Optional[str],
        status_detail: Optional[str],
        results: list[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            content_row = conn.execute("SELECT id FROM contents WHERE id = ?", (content_id,)).fetchone()
            if not content_row:
                return None

            success_count = 0
            failed_count = 0
            for res in results:
                raw_pid = str(res["page_id"]).strip()
                page_row = conn.execute(
                    "SELECT id, page_id FROM pages WHERE page_id = ?",
                    (raw_pid,),
                ).fetchone()
                if not page_row and raw_pid.isdigit():
                    page_row = conn.execute(
                        "SELECT id, page_id FROM pages WHERE id = ?",
                        (int(raw_pid),),
                    ).fetchone()

                page_pk = page_row["id"] if page_row else None
                fb_pid = page_row["page_id"] if page_row else raw_pid
                res_status = res["status"]
                if res_status == "success":
                    success_count += 1
                else:
                    failed_count += 1

                conn.execute(
                    """
                    INSERT INTO publish_logs (content_id, page_id, fb_page_id, status, post_url, error_message, posted_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        content_id,
                        page_pk,
                        fb_pid,
                        res_status,
                        res.get("post_url", "").strip(),
                        res.get("error_message", "").strip(),
                        now,
                    ),
                )

            total = success_count + failed_count
            final_status = status
            if not final_status:
                if total == 0:
                    final_status = "posted"
                elif success_count > 0:
                    final_status = "posted"
                else:
                    final_status = "error"

            final_detail = (status_detail or "").strip()
            if not final_detail and total > 0:
                final_detail = f"Thành công {success_count}/{total} Page"

            posted_at = now if final_status in ("posted", "error") else None
            conn.execute(
                """
                UPDATE contents
                SET status = ?, status_detail = ?, posted_at = COALESCE(?, posted_at)
                WHERE id = ?
                """,
                (final_status, final_detail, posted_at, content_id),
            )

        return {
            "content": self.get_by_id(content_id),
            "logs_recorded": len(results),
            "success_count": success_count,
            "failed_count": failed_count,
        }

    def stats(self, tz_offset_hours: int = 7) -> dict[str, int]:
        start_utc, end_utc = today_utc_bounds(tz_offset_hours)
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END), 0) AS scheduled,
                    COALESCE(SUM(CASE WHEN status = 'processing' THEN 1 ELSE 0 END), 0) AS processing,
                    COALESCE(SUM(CASE WHEN status = 'posted' THEN 1 ELSE 0 END), 0) AS posted,
                    COALESCE(SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0) AS error,
                    COALESCE(SUM(CASE WHEN status = 'posted' AND posted_at >= ? AND posted_at < ? THEN 1 ELSE 0 END), 0) AS posted_today
                FROM contents
                """,
                (start_utc, end_utc),
            ).fetchone()
            return dict(row) if row else {
                "total": 0,
                "scheduled": 0,
                "processing": 0,
                "posted": 0,
                "error": 0,
                "posted_today": 0,
            }

    def recent_logs(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    pl.*,
                    c.caption AS content_caption,
                    c.video_id AS video_id,
                    g.name AS group_name,
                    COALESCE(p.page_name, pl.fb_page_id) AS page_name
                FROM publish_logs pl
                JOIN contents c ON c.id = pl.content_id
                JOIN groups g ON g.id = c.group_id
                LEFT JOIN pages p ON p.id = pl.page_id
                ORDER BY pl.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
