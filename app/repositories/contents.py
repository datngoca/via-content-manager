"""Repository for Content Plan and Publish Logs."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.database import Database
from app.repositories.analytics import extract_fb_post_id
from app.services.product_preview import get_cached_images_map
from app.utils import (
    extract_tiktok_video_id,
    parse_product_items,
    split_product_links,
    today_utc_bounds,
    utc_now_iso,
)

VALID_CONTENT_STATUSES = ("scheduled", "processing", "posted", "error")


class ContentRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def count_contents(
        self,
        group_id: Optional[int] = None,
        status: Optional[str] = None,
        statuses: Optional[tuple[str, ...]] = None,
        has_issues: bool = False,
        search: Optional[str] = None,
    ) -> int:
        query = "SELECT COUNT(*) AS cnt FROM contents c WHERE 1=1"
        params: list[Any] = []
        if group_id is not None:
            query += " AND c.group_id = ?"
            params.append(group_id)
        if has_issues:
            query += (
                " AND (c.status IN ('error', 'processing') "
                "OR EXISTS (SELECT 1 FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'failed'))"
            )
        elif status and status in VALID_CONTENT_STATUSES:
            query += " AND c.status = ?"
            params.append(status)
        elif statuses:
            valid = [s for s in statuses if s in VALID_CONTENT_STATUSES]
            if valid:
                placeholders = ",".join("?" for _ in valid)
                query += f" AND c.status IN ({placeholders})"
                params.extend(valid)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (c.caption LIKE ? OR c.video_url LIKE ? OR c.video_id LIKE ? OR c.product_links LIKE ? OR c.status_detail LIKE ?)"
            params.extend([like, like, like, like, like])
        with self.db.connect() as conn:
            row = conn.execute(query, params).fetchone()
            return int(row["cnt"]) if row else 0

    def list_contents(
        self,
        group_id: Optional[int] = None,
        status: Optional[str] = None,
        statuses: Optional[tuple[str, ...]] = None,
        has_issues: bool = False,
        search: Optional[str] = None,
        sort: str = "newest",
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        query = """
            SELECT
                c.*,
                g.name AS group_name,
                g.slug AS group_slug,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id) AS total_logs,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'success') AS success_logs,
                (SELECT COUNT(*) FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'failed') AS failed_logs,
                (SELECT pl.error_message FROM publish_logs pl
                 WHERE pl.content_id = c.id AND pl.status = 'failed' AND pl.error_message != ''
                 ORDER BY pl.id DESC LIMIT 1) AS latest_error
            FROM contents c
            JOIN groups g ON g.id = c.group_id
            WHERE 1=1
        """
        params: list[Any] = []
        if group_id is not None:
            query += " AND c.group_id = ?"
            params.append(group_id)
        if has_issues:
            query += (
                " AND (c.status IN ('error', 'processing') "
                "OR EXISTS (SELECT 1 FROM publish_logs pl WHERE pl.content_id = c.id AND pl.status = 'failed'))"
            )
        elif status and status in VALID_CONTENT_STATUSES:
            query += " AND c.status = ?"
            params.append(status)
        elif statuses:
            valid = [s for s in statuses if s in VALID_CONTENT_STATUSES]
            if valid:
                placeholders = ",".join("?" for _ in valid)
                query += f" AND c.status IN ({placeholders})"
                params.extend(valid)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (c.caption LIKE ? OR c.video_url LIKE ? OR c.video_id LIKE ? OR c.product_links LIKE ? OR c.status_detail LIKE ?)"
            params.extend([like, like, like, like, like])

        order_clauses = {
            "newest": "c.id DESC",
            "queue": (
                "CASE c.status WHEN 'scheduled' THEN 0 WHEN 'processing' THEN 1 WHEN 'error' THEN 2 ELSE 3 END ASC, "
                "c.priority DESC, "
                "CASE WHEN c.scheduled_at IS NULL OR c.scheduled_at = '' THEN 1 ELSE 0 END ASC, "
                "c.scheduled_at ASC, c.id ASC"
            ),
            "scheduled_asc": (
                "c.priority DESC, "
                "CASE WHEN c.scheduled_at IS NULL OR c.scheduled_at = '' THEN 1 ELSE 0 END ASC, "
                "c.scheduled_at ASC, c.id ASC"
            ),
            "scheduled_desc": (
                "CASE WHEN c.scheduled_at IS NULL OR c.scheduled_at = '' THEN 1 ELSE 0 END ASC, "
                "c.scheduled_at DESC, c.id DESC"
            ),
            "posted_desc": (
                "CASE WHEN c.posted_at IS NULL OR c.posted_at = '' THEN 1 ELSE 0 END ASC, "
                "c.posted_at DESC, c.id DESC"
            ),
        }
        order_by = order_clauses.get(sort, order_clauses["newest"])
        query += f" ORDER BY {order_by} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(query, params).fetchall()]
            all_urls: list[str] = []
            for row in rows:
                row["product_links_list"] = split_product_links(row.get("product_links", ""))
                items = parse_product_items(row.get("product_links", ""))
                row["product_items"] = items
                if row.get("video_url"):
                    all_urls.append(row["video_url"])
                for prod in items:
                    if prod.get("url"):
                        all_urls.append(prod["url"])

            cached = get_cached_images_map(self.db, all_urls)
            for row in rows:
                v_info = cached.get((row.get("video_url") or "").strip())
                row["video_thumb_url"] = v_info["image_url"] if v_info else ""
                row["video_thumb_status"] = v_info["status"] if v_info else ""
                for prod in row["product_items"]:
                    info = cached.get(prod.get("url", ""))
                    prod["image_url"] = info["image_url"] if info else ""
                    prod["image_status"] = info["status"] if info else ""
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
            items = parse_product_items(data.get("product_links", ""))
            urls_to_check = [p["url"] for p in items if p.get("url")]
            if data.get("video_url"):
                urls_to_check.append(data["video_url"])
            cached = get_cached_images_map(self.db, urls_to_check)
            v_info = cached.get((data.get("video_url") or "").strip())
            data["video_thumb_url"] = v_info["image_url"] if v_info else ""
            data["video_thumb_status"] = v_info["status"] if v_info else ""
            for prod in items:
                info = cached.get(prod.get("url", ""))
                prod["image_url"] = info["image_url"] if info else ""
                prod["image_status"] = info["status"] if info else ""
            data["product_items"] = items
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

    def update_schedule(self, content_id: int, scheduled_at: Optional[str]) -> Optional[dict[str, Any]]:
        sched = scheduled_at.strip() if scheduled_at and scheduled_at.strip() else None
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE contents SET scheduled_at = ? WHERE id = ?",
                (sched, content_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_by_id(content_id)

    def prioritize_next(self, content_id: int) -> Optional[dict[str, Any]]:
        """Promote a scheduled content to the very top of its group's n8n queue."""
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute(
                "SELECT id, group_id, scheduled_at FROM contents WHERE id = ?",
                (content_id,),
            ).fetchone()
            if not row:
                return None
            max_row = conn.execute(
                "SELECT COALESCE(MAX(priority), 0) AS max_p FROM contents WHERE group_id = ? AND status = 'scheduled'",
                (row["group_id"],),
            ).fetchone()
            next_priority = int(max_row["max_p"]) + 1
            # Clear future scheduled_at if it would block immediate n8n pickup
            new_sched = row["scheduled_at"]
            if new_sched and new_sched > now:
                new_sched = None
            conn.execute(
                "UPDATE contents SET priority = ?, status = 'scheduled', scheduled_at = ? WHERE id = ?",
                (next_priority, new_sched, content_id),
            )
        return self.get_by_id(content_id)

    def clear_priority(self, content_id: int) -> Optional[dict[str, Any]]:
        with self.db.transaction() as conn:
            cur = conn.execute("UPDATE contents SET priority = 0 WHERE id = ?", (content_id,))
            if cur.rowcount == 0:
                return None
        return self.get_by_id(content_id)

    def get_next_up_ids(self, group_id: Optional[int] = None) -> set[int]:
        """Return content IDs that are currently #1 to be picked up next by n8n per group."""
        now = utc_now_iso()
        next_ids: set[int] = set()
        with self.db.connect() as conn:
            if group_id is not None:
                group_ids = [group_id]
            else:
                group_ids = [r["id"] for r in conn.execute("SELECT id FROM groups").fetchall()]
            for gid in group_ids:
                row = conn.execute(
                    """
                    SELECT id FROM contents
                    WHERE group_id = ?
                      AND status = 'scheduled'
                      AND (scheduled_at IS NULL OR scheduled_at = '' OR scheduled_at <= ?)
                    ORDER BY priority DESC,
                             CASE WHEN scheduled_at IS NULL OR scheduled_at = '' THEN 1 ELSE 0 END ASC,
                             scheduled_at ASC,
                             id ASC
                    LIMIT 1
                    """,
                    (gid, now),
                ).fetchone()
                if row:
                    next_ids.add(int(row["id"]))
        return next_ids

    def bulk_insert_csv(
        self,
        group_id: int,
        rows: list[dict[str, str]],
        start_at_utc: Optional[str] = None,
        interval_hours: float = 0.0,
    ) -> int:
        now = utc_now_iso()
        inserted = 0
        start_dt: Optional[datetime] = None
        if start_at_utc:
            try:
                start_dt = datetime.strptime(start_at_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except ValueError:
                start_dt = None

        with self.db.transaction() as conn:
            for idx, row in enumerate(rows):
                sched = row.get("scheduled_at") or None
                if not sched and start_dt is not None:
                    slot = start_dt + timedelta(hours=interval_hours * idx)
                    sched = slot.strftime("%Y-%m-%dT%H:%M:%SZ")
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

    def group_publish_summary(self, group_id: Optional[int] = None) -> dict[str, Any]:
        """Return content counts and publish_logs success/fail stats (overall or for a specific group)."""
        where_c = "WHERE group_id = ?" if group_id is not None else ""
        where_pl = "WHERE c.group_id = ?" if group_id is not None else ""
        params = (group_id,) if group_id is not None else ()

        with self.db.connect() as conn:
            c_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN status = 'scheduled' THEN 1 ELSE 0 END), 0) AS scheduled,
                    COALESCE(SUM(CASE WHEN status = 'processing' THEN 1 ELSE 0 END), 0) AS processing,
                    COALESCE(SUM(CASE WHEN status = 'posted' THEN 1 ELSE 0 END), 0) AS posted,
                    COALESCE(SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END), 0) AS error,
                    COALESCE(SUM(CASE WHEN status IN ('error', 'processing')
                        OR EXISTS (SELECT 1 FROM publish_logs pl WHERE pl.content_id = contents.id AND pl.status = 'failed')
                        THEN 1 ELSE 0 END), 0) AS issues_count
                FROM contents
                {where_c}
                """,
                params,
            ).fetchone()

            pl_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_logs,
                    COALESCE(SUM(CASE WHEN pl.status = 'success' THEN 1 ELSE 0 END), 0) AS success_logs,
                    COALESCE(SUM(CASE WHEN pl.status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_logs
                FROM publish_logs pl
                JOIN contents c ON c.id = pl.content_id
                {where_pl}
                """,
                params,
            ).fetchone()

        summary = dict(c_row) if c_row else {"total": 0, "scheduled": 0, "processing": 0, "posted": 0, "error": 0}
        logs = dict(pl_row) if pl_row else {"total_logs": 0, "success_logs": 0, "failed_logs": 0}
        total_logs = logs["total_logs"] or 0
        success_rate = round((logs["success_logs"] / total_logs) * 100, 1) if total_logs > 0 else 0.0
        return {**summary, **logs, "success_rate": success_rate}

    def delete(self, content_id: int) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM contents WHERE id = ?", (content_id,))
            return cur.rowcount > 0

    def bulk_delete(self, content_ids: list[int]) -> int:
        clean_ids = list({int(cid) for cid in content_ids if int(cid) > 0})
        if not clean_ids:
            return 0
        placeholders = ",".join("?" for _ in clean_ids)
        with self.db.transaction(immediate=True) as conn:
            cur = conn.execute(f"DELETE FROM contents WHERE id IN ({placeholders})", clean_ids)
            return cur.rowcount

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
                    ORDER BY priority DESC,
                             CASE WHEN scheduled_at IS NULL OR scheduled_at = '' THEN 1 ELSE 0 END ASC,
                             scheduled_at ASC,
                             id ASC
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
                    ORDER BY priority DESC,
                             CASE WHEN scheduled_at IS NULL OR scheduled_at = '' THEN 1 ELSE 0 END ASC,
                             scheduled_at ASC,
                             id ASC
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
                        "priority": item.get("priority", 0),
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

                post_url_clean = res.get("post_url", "").strip()
                fb_post_id = extract_fb_post_id(post_url_clean)
                conn.execute(
                    """
                    INSERT INTO publish_logs (content_id, page_id, fb_page_id, fb_post_id, status, post_url, error_message, posted_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        content_id,
                        page_pk,
                        fb_pid,
                        fb_post_id,
                        res_status,
                        post_url_clean,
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
                    COALESCE(SUM(CASE WHEN status IN ('error', 'processing')
                        OR EXISTS (SELECT 1 FROM publish_logs pl WHERE pl.content_id = contents.id AND pl.status = 'failed')
                        THEN 1 ELSE 0 END), 0) AS issues_count,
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
