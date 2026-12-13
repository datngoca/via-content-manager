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


URL_REGEX = re.compile(r"(https?://[^\s<>\"']+)")


def parse_product_items(raw_links: str) -> list[dict[str, str]]:
    """
    Parse pipe-separated product links into structured {label, url, raw} items
    so the UI can display clean product names and clickable links.
    """
    items: list[dict[str, str]] = []
    for part in split_product_links(raw_links):
        m = URL_REGEX.search(part)
        url = m.group(1).rstrip(".,);]") if m else ""
        label = URL_REGEX.sub("", part).strip(" :-–—|✨👇🔗👉\t\n")
        # Trim common verbose prefix/suffix so product name stands out
        label = re.sub(r"^(?:Black Friday Deal:\s*)?(?:Here'?s\s+the\s+)", "", label, flags=re.I)
        label = re.sub(r"\s+you asked for[!.\s✨👇🔗]*$", "", label, flags=re.I).strip(" :-–—")
        if not label and url:
            parsed = urlparse(url)
            label = parsed.netloc + parsed.path
        items.append({"label": label or part, "url": url, "raw": part})
    return items


def local_dt_to_utc_iso(raw_dt: str | None, tz_offset_hours: int = 7) -> str | None:
    """Convert local datetime-local string ('YYYY-MM-DDTHH:MM') or ISO string to UTC ISO."""
    if not raw_dt or not raw_dt.strip():
        return None
    s = raw_dt.strip()
    if s.endswith("Z"):
        return s
    tz = timezone(timedelta(hours=tz_offset_hours))
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt_local = datetime.strptime(s, fmt).replace(tzinfo=tz)
            return dt_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
    return s


def _parse_utc_iso(raw_iso: str | None) -> datetime | None:
    if not raw_iso or not raw_iso.strip():
        return None
    s = raw_iso.strip()
    for fmt in ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def utc_iso_to_local_display(raw_iso: str | None, tz_offset_hours: int = 7) -> str:
    dt = _parse_utc_iso(raw_iso)
    if not dt:
        return raw_iso or ""
    tz = timezone(timedelta(hours=tz_offset_hours))
    return dt.astimezone(tz).strftime("%d/%m/%Y %H:%M")


def utc_iso_to_local_input(raw_iso: str | None, tz_offset_hours: int = 7) -> str:
    dt = _parse_utc_iso(raw_iso)
    if not dt:
        return ""
    tz = timezone(timedelta(hours=tz_offset_hours))
    return dt.astimezone(tz).strftime("%Y-%m-%dT%H:%M")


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


def parse_bulk_contents_tsv(raw_text: str, default_status: str = "scheduled") -> list[dict[str, str]]:
    """
    Parse pasted Excel / Google Sheets tab-separated rows:
    Column 1: Content (Caption)
    Column 2: Video URL (TikTok / Douyin)
    Column 3: Link sp (product_links, optional)
    Column 4: Status (optional, defaults to default_status)
    Uses csv.reader with delimiter='\t' to safely handle quoted multi-line captions.
    """
    if not raw_text or not raw_text.strip():
        return []

    reader = csv.reader(io.StringIO(raw_text.strip()), delimiter="\t")
    rows: list[dict[str, str]] = []

    for cols in reader:
        cleaned = [c.strip() for c in cols]
        if not any(cleaned):
            continue

        # Skip header row if copied from Sheet
        first_low = cleaned[0].lower()
        second_low = cleaned[1].lower() if len(cleaned) > 1 else ""
        if first_low in ("content", "caption", "nội dung", "noi dung") and second_low in ("url", "video_url", "link"):
            continue

        caption = ""
        video_url = ""
        product_links = ""
        raw_status = ""

        if len(cleaned) >= 3:
            caption = cleaned[0]
            video_url = cleaned[1]
            product_links = cleaned[2]
            if len(cleaned) >= 4 and cleaned[3]:
                raw_status = cleaned[3]
        elif len(cleaned) == 2:
            if cleaned[1].startswith(("http://", "https://")):
                caption, video_url = cleaned[0], cleaned[1]
            elif cleaned[0].startswith(("http://", "https://")):
                video_url, product_links = cleaned[0], cleaned[1]
            else:
                caption, video_url = cleaned[0], cleaned[1]
        else:
            # Single column: treat as URL if it looks like a link, otherwise skip
            if cleaned[0].startswith(("http://", "https://")):
                video_url = cleaned[0]
            else:
                continue

        if not video_url and not caption:
            continue

        video_id = extract_tiktok_video_id(video_url)
        if not video_id and video_url:
            m_vid = re.search(r"/video/(\d{10,25})", video_url)
            if m_vid:
                video_id = m_vid.group(1)

        status = normalize_content_status(raw_status) if raw_status else normalize_content_status(default_status)

        rows.append(
            {
                "caption": caption,
                "video_url": video_url,
                "video_id": video_id,
                "product_links": product_links,
                "status": status,
                "scheduled_at": "",
            }
        )
    return rows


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
