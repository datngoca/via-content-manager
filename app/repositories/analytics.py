"""Repository for Post/Reel performance metrics and trending leaderboards."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from app.database import Database
from app.services.product_preview import get_cached_images_map
from app.utils import parse_product_items, utc_now_iso

FB_POST_ID_RE = re.compile(r"facebook\.com/(?:reel/|videos/|posts/|permalink\.php\?story_fbid=)?([0-9_]{6,50})", re.I)


def extract_fb_post_id(post_url: str) -> str:
    if not post_url:
        return ""
    m = FB_POST_ID_RE.search(post_url.strip())
    return m.group(1) if m else ""


class AnalyticsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def backfill_fb_post_ids(self) -> int:
        """Populate fb_post_id from post_url for legacy publish_logs rows."""
        updated = 0
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT id, post_url FROM publish_logs WHERE fb_post_id = '' AND post_url != ''"
            ).fetchall()
            for r in rows:
                pid = extract_fb_post_id(r["post_url"])
                if pid:
                    conn.execute("UPDATE publish_logs SET fb_post_id = ? WHERE id = ?", (pid, r["id"]))
                    updated += 1
        return updated

    def list_posts_for_n8n_metrics(
        self,
        via_name: Optional[str] = None,
        group_slug: Optional[str] = None,
        fb_page_id: Optional[str] = None,
        days: int = 30,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Return successful published posts so n8n can fetch their Reels views/engagement."""
        self.backfill_fb_post_ids()
        query = """
            SELECT
                pl.id AS publish_log_id,
                pl.content_id,
                pl.fb_post_id,
                pl.post_url,
                pl.posted_at,
                pl.views,
                pl.likes,
                pl.comments,
                pl.shares,
                pl.metrics_updated_at,
                COALESCE(p.page_id, pl.fb_page_id) AS page_id,
                COALESCE(p.page_name, pl.fb_page_id) AS page_name,
                g.slug AS group_slug,
                g.name AS group_name,
                COALESCE(v.name, '') AS via_name,
                COALESCE(v.n8n_credential_id, '') AS n8n_credential_id,
                COALESCE(v.proxy, '') AS proxy
            FROM publish_logs pl
            JOIN contents c ON c.id = pl.content_id
            JOIN groups g ON g.id = c.group_id
            LEFT JOIN pages p ON p.id = pl.page_id
            LEFT JOIN vias v ON v.id = p.via_id
            WHERE pl.status = 'success'
              AND (pl.post_url != '' OR pl.fb_post_id != '')
        """
        params: list[Any] = []
        if days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            query += " AND pl.posted_at >= ?"
            params.append(cutoff)
        if via_name:
            query += " AND (v.name = ? OR CAST(v.id AS TEXT) = ?)"
            params.extend([via_name.strip(), via_name.strip()])
        if group_slug:
            query += " AND (g.slug = ? OR CAST(g.id AS TEXT) = ?)"
            params.extend([group_slug.strip(), group_slug.strip()])
        if fb_page_id:
            query += " AND (p.page_id = ? OR pl.fb_page_id = ?)"
            params.extend([fb_page_id.strip(), fb_page_id.strip()])

        query += " ORDER BY pl.posted_at DESC LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def upsert_post_metrics(self, items: list[dict[str, Any]]) -> dict[str, int]:
        """Update views/likes/comments/shares & compute views_delta for a batch of published posts."""
        self.backfill_fb_post_ids()
        now = utc_now_iso()
        updated = 0
        not_found = 0

        with self.db.transaction(immediate=True) as conn:
            for item in items:
                log_row = None
                pl_id = item.get("publish_log_id")
                fb_post_id = (item.get("fb_post_id") or "").strip()
                post_url = (item.get("post_url") or "").strip()
                if not fb_post_id and post_url:
                    fb_post_id = extract_fb_post_id(post_url)

                if pl_id:
                    log_row = conn.execute(
                        "SELECT id, views FROM publish_logs WHERE id = ?",
                        (int(pl_id),),
                    ).fetchone()
                if not log_row and fb_post_id:
                    log_row = conn.execute(
                        "SELECT id, views FROM publish_logs WHERE fb_post_id = ? ORDER BY id DESC LIMIT 1",
                        (fb_post_id,),
                    ).fetchone()
                if not log_row and post_url:
                    log_row = conn.execute(
                        "SELECT id, views FROM publish_logs WHERE post_url = ? ORDER BY id DESC LIMIT 1",
                        (post_url,),
                    ).fetchone()

                if not log_row:
                    not_found += 1
                    continue

                old_views = int(log_row["views"] or 0)
                new_views = max(0, int(item.get("views", 0)))
                delta = max(0, new_views - old_views) if old_views > 0 else new_views

                conn.execute(
                    """
                    UPDATE publish_logs
                    SET fb_post_id = CASE WHEN fb_post_id = '' THEN ? ELSE fb_post_id END,
                        prev_views = ?,
                        views = ?,
                        views_delta = ?,
                        likes = ?,
                        comments = ?,
                        shares = ?,
                        metrics_updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        fb_post_id,
                        old_views,
                        new_views,
                        delta,
                        max(0, int(item.get("likes", 0))),
                        max(0, int(item.get("comments", 0))),
                        max(0, int(item.get("shares", 0))),
                        now,
                        log_row["id"],
                    ),
                )
                updated += 1

        return {"updated": updated, "not_found": not_found}

    def list_trending_posts(
        self,
        page_pk: Optional[int] = None,
        group_id: Optional[int] = None,
        days: int = 30,
        min_views: int = 0,
        sort: str = "views_desc",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """List published posts ranked by views, growth (delta), or engagement."""
        query = """
            SELECT
                pl.id AS publish_log_id,
                pl.content_id,
                pl.page_id AS page_pk,
                COALESCE(p.page_name, pl.fb_page_id) AS page_name,
                COALESCE(p.page_id, pl.fb_page_id) AS fb_page_id,
                pl.fb_post_id,
                pl.post_url,
                pl.views,
                pl.prev_views,
                pl.views_delta,
                pl.likes,
                pl.comments,
                pl.shares,
                (pl.likes + pl.comments + pl.shares) AS engagement,
                COALESCE(NULLIF(pl.posted_at, ''), c.posted_at, '') AS posted_at,
                pl.metrics_updated_at,
                c.caption,
                c.video_url,
                c.video_id,
                c.product_links,
                g.id AS group_id,
                g.name AS group_name
            FROM publish_logs pl
            JOIN contents c ON c.id = pl.content_id
            JOIN groups g ON g.id = c.group_id
            LEFT JOIN pages p ON p.id = pl.page_id
            WHERE pl.status = 'success'
        """
        params: list[Any] = []
        if page_pk is not None:
            query += " AND pl.page_id = ?"
            params.append(page_pk)
        if group_id is not None:
            query += " AND c.group_id = ?"
            params.append(group_id)
        if days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            query += " AND pl.posted_at >= ?"
            params.append(cutoff)
        if min_views > 0:
            query += " AND pl.views >= ?"
            params.append(min_views)

        order_map = {
            "views_desc": "pl.views DESC, pl.views_delta DESC, pl.id DESC",
            "delta_desc": "pl.views_delta DESC, pl.views DESC, pl.id DESC",
            "engagement_desc": "(pl.likes + pl.comments + pl.shares) DESC, pl.views DESC",
            "recent": "pl.posted_at DESC, pl.id DESC",
        }
        query += f" ORDER BY {order_map.get(sort, order_map['views_desc'])} LIMIT ?"
        params.append(limit)

        with self.db.connect() as conn:
            rows = [dict(r) for r in conn.execute(query, params).fetchall()]
            all_urls: list[str] = []
            for row in rows:
                prods = parse_product_items(row.get("product_links", ""))
                row["product_items"] = prods
                for prod in prods:
                    if prod.get("url"):
                        all_urls.append(prod["url"])

            cached = get_cached_images_map(self.db, all_urls)
            for row in rows:
                for prod in row["product_items"]:
                    info = cached.get(prod.get("url", ""))
                    prod["image_url"] = info["image_url"] if info else ""
                    prod["image_status"] = info["status"] if info else ""
            return rows

    def page_leaderboard(
        self,
        group_id: Optional[int] = None,
        days: int = 30,
        trend_threshold: int = 5000,
    ) -> list[dict[str, Any]]:
        """Aggregate views, top post views, and trending post count per Fanpage."""
        query = """
            SELECT
                p.id AS page_pk,
                p.page_name,
                p.page_id AS fb_page_id,
                g.name AS group_name,
                COUNT(pl.id) AS total_posts,
                COALESCE(SUM(pl.views), 0) AS total_views,
                COALESCE(SUM(pl.views_delta), 0) AS total_delta,
                COALESCE(MAX(pl.views), 0) AS max_views,
                COALESCE(SUM(CASE WHEN pl.views >= ? THEN 1 ELSE 0 END), 0) AS trending_posts,
                COALESCE(SUM(pl.likes + pl.comments + pl.shares), 0) AS total_engagement,
                MAX(pl.posted_at) AS last_posted_at,
                MAX(pl.metrics_updated_at) AS last_updated_at
            FROM pages p
            LEFT JOIN groups g ON g.id = p.group_id
            LEFT JOIN publish_logs pl ON pl.page_id = p.id AND pl.status = 'success'
        """
        params: list[Any] = [trend_threshold]
        if days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            query += " AND pl.posted_at >= ?"
            params.append(cutoff)

        query += " WHERE 1=1"
        if group_id is not None:
            query += " AND p.group_id = ?"
            params.append(group_id)

        query += " GROUP BY p.id HAVING total_posts > 0 ORDER BY total_views DESC, max_views DESC, total_posts DESC"
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def summary(
        self,
        page_pk: Optional[int] = None,
        group_id: Optional[int] = None,
        days: int = 30,
        trend_threshold: int = 5000,
    ) -> dict[str, int]:
        query = """
            SELECT
                COUNT(pl.id) AS total_posts,
                COALESCE(SUM(pl.views), 0) AS total_views,
                COALESCE(SUM(pl.views_delta), 0) AS total_delta,
                COALESCE(SUM(pl.likes + pl.comments + pl.shares), 0) AS total_engagement,
                COALESCE(SUM(CASE WHEN pl.views >= ? THEN 1 ELSE 0 END), 0) AS trending_count,
                COALESCE(MAX(pl.views), 0) AS max_views,
                MAX(pl.metrics_updated_at) AS last_updated_at
            FROM publish_logs pl
            JOIN contents c ON c.id = pl.content_id
            WHERE pl.status = 'success'
        """
        params: list[Any] = [trend_threshold]
        if page_pk is not None:
            query += " AND pl.page_id = ?"
            params.append(page_pk)
        if group_id is not None:
            query += " AND c.group_id = ?"
            params.append(group_id)
        if days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            query += " AND pl.posted_at >= ?"
            params.append(cutoff)

        with self.db.connect() as conn:
            row = conn.execute(query, params).fetchone()
            return dict(row) if row else {
                "total_posts": 0,
                "total_views": 0,
                "total_delta": 0,
                "total_engagement": 0,
                "trending_count": 0,
                "max_views": 0,
                "last_updated_at": None,
            }
