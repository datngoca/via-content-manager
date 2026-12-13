"""Import Via, Group, Page, Content Plan, and Publish Logs from Google Sheets (.xlsx) into SQLite."""

from __future__ import annotations

import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import openpyxl

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings
from app.database import Database
from app.utils import extract_tiktok_video_id, slugify, utc_now_iso

CONTENT_TABS = [
    "Via 1 - Home Decor",
    "Via 2 - Home Decor",
    "Via 2 - Pet",
    "Via 3 - Home Decor",
    "VN-DECOR",
]


def clean_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.endswith(".0") and s[:-2].isdigit():
        return s[:-2]
    return s


def extract_primary_proxy(raw: str) -> str:
    if not raw:
        return ""
    # Match IP:PORT:USER:PASS or USER:PASS@IP:PORT
    m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}:\d{2,5}:[^\s|()]+:[^\s|()]+)", raw)
    if m:
        return m.group(1)
    m2 = re.search(r"([^\s|()]+:[^\s|()]+@\d{1,3}(?:\.\d{1,3}){3}:\d{2,5})", raw)
    if m2:
        return m2.group(1)
    return raw.strip()


def map_via_status(raw_status: str) -> str:
    low = raw_status.lower()
    if "die" in low or "🔴" in raw_status:
        return "disabled"
    if "checkpoint" in low:
        return "checkpoint"
    if "chờ login" in low or "cho login" in low:
        return "disabled"
    return "active"


def map_content_status(raw_status: str) -> str:
    low = raw_status.strip().lower()
    if low in ("đã đăng", "da dang", "posted", "done"):
        return "posted"
    if low.startswith("lỗi") or low.startswith("loi") or "error" in low or "failed" in low:
        return "error"
    if low in ("processing", "đang đăng"):
        return "processing"
    return "scheduled"


def parse_vn_datetime(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.strftime("%Y-%m-%dT%H:%M:%SZ")
    s = str(raw).strip()
    if not s:
        return None
    for fmt in ("%H:%M:%S %d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            continue
    return s


def get_merged_value(ws, row: int, col: int) -> Any:
    val = ws.cell(row=row, column=col).value
    if val is not None:
        return val
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row and rng.min_col <= col <= rng.max_col:
            return ws.cell(row=rng.min_row, column=rng.min_col).value
    return None


def import_xlsx(xlsx_path: Path, reset_existing: bool = False) -> dict[str, int]:
    settings = get_settings()
    db = Database(settings.database_path, settings.migrations_dir)
    db.run_migrations()

    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    now = utc_now_iso()
    counts = {"vias": 0, "groups": 0, "pages": 0, "contents": 0, "publish_logs": 0}

    with db.transaction(immediate=True) as conn:
        if reset_existing:
            conn.execute("DELETE FROM publish_logs")
            conn.execute("DELETE FROM contents")
            conn.execute("DELETE FROM pages")
            conn.execute("DELETE FROM groups")
            conn.execute("DELETE FROM vias")

        # 1. Import Groups from CONTENT_TABS
        group_map: dict[str, int] = {}
        for tab in CONTENT_TABS:
            if tab not in wb.sheetnames:
                continue
            slug = slugify(tab)
            existing = conn.execute("SELECT id FROM groups WHERE slug = ?", (slug,)).fetchone()
            if existing:
                group_map[tab] = existing["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO groups (name, slug, description, created_at) VALUES (?, ?, ?, ?)",
                    (tab, slug, f"Imported from Google Sheet tab '{tab}'", now),
                )
                group_map[tab] = int(cur.lastrowid)
                counts["groups"] += 1

        # 2. Import Vias from 'Via' tab
        via_map: dict[str, int] = {}
        if "Via" in wb.sheetnames:
            ws_via = wb["Via"]
            for r in range(2, ws_via.max_row + 1):
                name = clean_str(ws_via.cell(r, 11).value)  # Col K: Tên Gợi Nhớ
                if not name:
                    continue
                uid = clean_str(ws_via.cell(r, 1).value)
                profile_id = clean_str(ws_via.cell(r, 9).value)
                raw_proxy = clean_str(ws_via.cell(r, 10).value)
                proxy = extract_primary_proxy(raw_proxy)
                raw_status = clean_str(ws_via.cell(r, 14).value)
                workflow = clean_str(ws_via.cell(r, 15).value)
                status = map_via_status(raw_status)

                note_parts = [p for p in [raw_status, f"Workflow: {workflow}" if workflow and workflow != "-" else ""] if p]
                notes = " | ".join(note_parts)

                existing = conn.execute("SELECT id FROM vias WHERE name = ?", (name,)).fetchone()
                if existing:
                    via_map[name] = existing["id"]
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO vias (name, uid, n8n_credential_id, proxy, status, notes, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (name, uid, profile_id, proxy, status, notes, now, now),
                    )
                    via_map[name] = int(cur.lastrowid)
                    counts["vias"] += 1

        # 3. Import Pages from 'Page' tab (resolving merged cells)
        page_by_name: dict[str, tuple[int, str]] = {}
        if "Page" in wb.sheetnames:
            ws_page = wb["Page"]
            for r in range(2, ws_page.max_row + 1):
                page_name = clean_str(ws_page.cell(r, 1).value)
                if not page_name:
                    continue
                raw_page_id = clean_str(ws_page.cell(r, 2).value)
                via_name = clean_str(get_merged_value(ws_page, r, 3))
                sheet_name = clean_str(get_merged_value(ws_page, r, 4))
                raw_alloc = clean_str(ws_page.cell(r, 5).value)
                extra_tag = clean_str(ws_page.cell(r, 6).value)

                # Assign Jedidiah Joseph to Via 3 - Home Decor since it appears there
                if not sheet_name and page_name.lower() == "jedidiah joseph":
                    sheet_name = "Via 3 - Home Decor"

                via_id = via_map.get(via_name)
                group_id = group_map.get(sheet_name)

                if not raw_page_id:
                    page_id = f"PENDING_{slugify(page_name).upper()}"
                    page_status = "paused"
                else:
                    page_id = raw_page_id
                    page_status = "paused" if "đang nuôi" in raw_alloc.lower() else "active"

                notes = " | ".join(p for p in [raw_alloc, extra_tag] if p)

                existing = conn.execute("SELECT id, page_id FROM pages WHERE page_id = ?", (page_id,)).fetchone()
                if existing:
                    page_by_name[page_name.lower()] = (existing["id"], existing["page_id"])
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO pages (page_name, page_id, via_id, group_id, status, notes, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (page_name, page_id, via_id, group_id, page_status, notes, now),
                    )
                    pk = int(cur.lastrowid)
                    page_by_name[page_name.lower()] = (pk, page_id)
                    counts["pages"] += 1

        # 4. Import Content Plan & Publish Logs from each Content Tab
        for tab in CONTENT_TABS:
            if tab not in wb.sheetnames or tab not in group_map:
                continue
            ws = wb[tab]
            group_id = group_map[tab]
            headers = [clean_str(ws.cell(1, c).value) for c in range(1, ws.max_column + 1)]

            def find_col(*names: str) -> Optional[int]:
                for target in names:
                    for idx, h in enumerate(headers):
                        if h.lower() == target.lower():
                            return idx
                return None

            c_caption = find_col("Content", "Caption")
            c_url = find_col("URL", "Video URL")
            c_links = find_col("Link sp", "Link sản phẩm")
            c_status = find_col("Trạng thái", "Status")
            c_err = find_col("Kết quả & Chi tiết lỗi")
            c_posted_at = find_col("Post ( Date time)", "Post (Date time)")
            c_detail = find_col("Chi tiết trạng thái")

            meta_cols = {
                i for i in (0, c_caption, c_url, c_links, c_status, c_err, c_posted_at, c_detail) if i is not None
            }
            page_cols: list[tuple[int, str]] = [
                (idx, h)
                for idx, h in enumerate(headers)
                if idx not in meta_cols and h and h.lower() not in ("stt",)
            ]

            for r in range(2, ws.max_row + 1):
                row_vals = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
                caption = clean_str(row_vals[c_caption]) if c_caption is not None else ""
                video_url = clean_str(row_vals[c_url]) if c_url is not None else ""
                product_links = clean_str(row_vals[c_links]) if c_links is not None else ""

                if not caption and not video_url:
                    continue

                raw_status = clean_str(row_vals[c_status]) if c_status is not None else ""
                status = map_content_status(raw_status)
                detail = clean_str(row_vals[c_detail]) if c_detail is not None else ""
                err_col = clean_str(row_vals[c_err]) if c_err is not None else ""
                status_detail = detail or err_col
                posted_at = parse_vn_datetime(row_vals[c_posted_at]) if c_posted_at is not None else None
                video_id = extract_tiktok_video_id(video_url)

                # Extract douyin / generic numeric video_id if TikTok regex didn't match
                if not video_id and video_url:
                    m_vid = re.search(r"/video/(\d{10,25})", video_url)
                    if m_vid:
                        video_id = m_vid.group(1)

                cur = conn.execute(
                    """
                    INSERT INTO contents (
                        group_id, caption, video_url, video_id, product_links,
                        status, scheduled_at, posted_at, status_detail, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        group_id,
                        caption,
                        video_url,
                        video_id,
                        product_links,
                        status,
                        posted_at,
                        status_detail,
                        now,
                    ),
                )
                content_id = int(cur.lastrowid)
                counts["contents"] += 1

                # Parse per-page horizontal result columns into publish_logs
                log_ts = posted_at or now
                for col_idx, p_header in page_cols:
                    cell_val = clean_str(row_vals[col_idx])
                    if not cell_val:
                        continue

                    page_pk: Optional[int] = None
                    fb_pid = p_header
                    matched = page_by_name.get(p_header.lower())
                    if matched:
                        page_pk, fb_pid = matched

                    if "facebook.com/" in cell_val.lower() or cell_val.startswith("http"):
                        post_url = cell_val if cell_val.startswith("http") else f"https://{cell_val}"
                        log_status = "success"
                        err_msg = ""
                    else:
                        post_url = ""
                        log_status = "failed"
                        err_msg = cell_val

                    conn.execute(
                        """
                        INSERT INTO publish_logs (
                            content_id, page_id, fb_page_id, status, post_url, error_message, posted_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (content_id, page_pk, fb_pid, log_status, post_url, err_msg, log_ts),
                    )
                    counts["publish_logs"] += 1

    return counts


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/import_google_sheet.py <path_to_xlsx> [--reset]")
        sys.exit(1)
    xlsx = Path(sys.argv[1])
    reset = "--reset" in sys.argv[2:]
    summary = import_xlsx(xlsx, reset_existing=reset)
    print("IMPORT SUMMARY:", summary)
