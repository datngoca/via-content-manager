"""Utility helpers: TikTok video_id extraction, slugification, CSV parsing, formatting."""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse


TIKTOK_ID_PATTERNS = [
    re.compile(r"/(?:video|photo)/(\d{10,25})"),
    re.compile(r"[?&]item_id=(\d{10,25})"),
    re.compile(r"tiktok\.com/.*?(\d{15,25})"),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_utc_bounds(tz_offset_hours: int = 7) -> tuple[str, str]:
    """Return UTC ISO start/end timestamps corresponding to 'today' in local timezone."""
    tz = timezone(timedelta(hours=tz_offset_hours))
    now_local = datetime.now(tz)
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    end_local = start_local + timedelta(days=1)
    start_utc = start_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    end_utc = end_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return start_utc, end_utc


def slugify(text: str) -> str:
    """Convert Vietnamese/Unicode string into a clean URL slug."""
    normalized = text.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFKD", normalized)
    ascii_str = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_str).strip("-")
    return slug or "group"


def extract_tiktok_video_id(url: str) -> str:
    """Extract numeric TikTok video ID from standard URLs, or fallback to short code."""
    if not url:
        return ""
    cleaned = url.strip()
    for pattern in TIKTOK_ID_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            return match.group(1)

    # Fallback for short links like https://vt.tiktok.com/ZS2abcXYZ/
    parsed = urlparse(cleaned)
    path_parts = [p for p in parsed.path.split("/") if p]
    if parsed.netloc and "tiktok" in parsed.netloc.lower() and path_parts:
        return path_parts[-1]
    return ""


def split_product_links(raw_links: str) -> list[str]:
    """Split pipe-separated product links/comments into a clean list."""
    if not raw_links:
        return []
    return [part.strip() for part in raw_links.split("|") if part.strip()]


def mask_proxy(proxy: str) -> str:
    """Mask password in host:port:user:pass for safe UI display."""
    if not proxy:
        return ""
    parts = proxy.strip().split(":")
    if len(parts) >= 4:
        return f"{parts[0]}:{parts[1]}:{parts[2]}:••••"
    return proxy.strip()


def normalize_content_status(raw_status: str) -> str:
    """Normalize Vietnamese or English status strings from CSV imports."""
    val = (raw_status or "").strip().lower()
    if val in ("", "scheduled", "chờ đăng", "cho dang", "pending", "new", "chưa đăng", "chua dang"):
        return "scheduled"
    if val in ("processing", "đang đăng", "dang dang", "running"):
        return "processing"
    if val in ("posted", "done", "đã đăng", "da dang", "success", "thành công", "thanh cong"):
        return "posted"
    if val in ("error", "failed", "lỗi", "loi"):
        return "error"
    return "scheduled"


def parse_bulk_pages_text(raw_text: str) -> list[tuple[str, str]]:
    """
    Parse pasted rows from Excel/Google Sheets: 'Page Name <tab> Page ID'.
    Also supports pipe '|' or comma ',' if tab is not present.
    """
    results: list[tuple[str, str]] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if "\t" in stripped:
            parts = [p.strip() for p in stripped.split("\t") if p.strip()]
        elif "|" in stripped:
            parts = [p.strip() for p in stripped.split("|") if p.strip()]
        elif "," in stripped:
            parts = [p.strip() for p in stripped.split(",", 1) if p.strip()]
        else:
            # Split on last whitespace if format is "My Page Name 104829103847"
            match = re.match(r"^(.*?)\s+(\d{5,30})$", stripped)
            if match:
                parts = [match.group(1).strip(), match.group(2).strip()]
            else:
                continue

        if len(parts) < 2:
            continue
        page_name, page_id = parts[0], parts[1]
        # Skip header row if user copied headers
        if page_id.lower() in ("page_id", "page id", "id", "fb_page_id"):
            continue
        if page_name and page_id:
            results.append((page_name, page_id))
    return results


def parse_content_csv(csv_bytes: bytes) -> list[dict[str, str]]:
    """
    Parse uploaded CSV content plan.
    Expected columns: Content, URL, Link sp, Trạng thái (and English equivalents).
    """
    text = csv_bytes.decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []

    def _find_value(row: dict[str, str | None], candidates: tuple[str, ...]) -> str:
        lowered = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        for key in candidates:
            if key in lowered and lowered[key] != "":
                return lowered[key]
        return ""

    rows: list[dict[str, str]] = []
    for raw_row in reader:
        video_url = _find_value(raw_row, ("url", "video_url", "link", "link video", "tiktok url"))
        caption = _find_value(raw_row, ("content", "caption", "nội dung", "noi dung", "text"))
        product_links = _find_value(
            raw_row, ("link sp", "product_links", "link sản phẩm", "link san pham", "affiliate", "comment")
        )
        raw_status = _find_value(raw_row, ("trạng thái", "trang thai", "status"))
        scheduled_at = _find_value(raw_row, ("scheduled_at", "lịch đăng", "lich dang"))

        if not video_url and not caption:
            continue

        rows.append(
            {
                "caption": caption,
                "video_url": video_url,
                "video_id": extract_tiktok_video_id(video_url),
                "product_links": product_links,
                "status": normalize_content_status(raw_status),
                "scheduled_at": scheduled_at or "",
            }
        )
    return rows
