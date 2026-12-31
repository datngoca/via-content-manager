"""Admin Web UI routes (Jinja2 + HTMX + Alpine.js)."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response

from app.auth import require_admin_redirect
from app.repositories.analytics import AnalyticsRepository
from app.repositories.contents import ContentRepository
from app.repositories.groups import GroupRepository
from app.repositories.pages import PageRepository
from app.repositories.vias import ViaRepository
from app.services.product_preview import (
    SAFE_THUMB_FILENAME_RE,
    get_or_fetch_product_image,
    get_or_fetch_video_thumbnail,
)
from app.utils import (
    local_dt_to_utc_iso,
    parse_bulk_contents_tsv,
    parse_bulk_pages_text,
    parse_content_csv,
)

router = APIRouter(dependencies=[Depends(require_admin_redirect)], tags=["admin-ui"])


def _redirect_with_flash(url: str, msg: str, kind: str = "success") -> RedirectResponse:
    sep = "&" if "?" in url else "?"
    return RedirectResponse(
        url=f"{url}{sep}flash={quote(msg)}&flash_type={quote(kind)}",
        status_code=303,
    )


def _base_context(request: Request, active_nav: str, **extra) -> dict:
    return {
        "active_nav": active_nav,
        "app_name": request.app.state.settings.app_name,
        "flash": request.query_params.get("flash", ""),
        "flash_type": request.query_params.get("flash_type", "success"),
        **extra,
    }


def _parse_optional_int(val: Optional[str]) -> Optional[int]:
    if val is None or val.strip() == "":
        return None
    try:
        return int(val)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Dashboard Overview
# ---------------------------------------------------------------------------
@router.get("/", response_class=HTMLResponse)
def dashboard_page(request: Request):
    db = request.app.state.db
    settings = request.app.state.settings
    via_repo = ViaRepository(db)
    page_repo = PageRepository(db)
    group_repo = GroupRepository(db)
    content_repo = ContentRepository(db)

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context=_base_context(
            request,
            "dashboard",
            via_stats=via_repo.stats(),
            page_stats=page_repo.stats(),
            content_stats=content_repo.stats(settings.timezone_offset_hours),
            groups=group_repo.list_groups(),
            error_contents=content_repo.list_contents(has_issues=True, sort="newest", limit=8),
            recent_logs=content_repo.recent_logs(limit=10),
        ),
    )


# ---------------------------------------------------------------------------
# Via Management
# ---------------------------------------------------------------------------
@router.get("/vias", response_class=HTMLResponse)
def vias_page(
    request: Request,
    status: str = Query(""),
    q: str = Query(""),
):
    repo = ViaRepository(request.app.state.db)
    vias = repo.list_vias(status=status or None, search=q or None)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="vias.html",
        context=_base_context(
            request,
            "vias",
            vias=vias,
            via_stats=repo.stats(),
            filter_status=status,
            filter_q=q,
        ),
    )


@router.post("/vias/create")
def vias_create(
    request: Request,
    name: str = Form(...),
    uid: str = Form(""),
    n8n_credential_id: str = Form(""),
    proxy: str = Form(""),
    status: str = Form("active"),
    notes: str = Form(""),
):
    repo = ViaRepository(request.app.state.db)
    if not name.strip():
        return _redirect_with_flash("/vias", "Tên Via không được để trống.", "error")
    try:
        repo.create(
            name=name,
            uid=uid,
            n8n_credential_id=n8n_credential_id,
            proxy=proxy,
            status=status,
            notes=notes,
        )
        return _redirect_with_flash("/vias", f"Đã thêm Via '{name.strip()}'.")
    except sqlite3.IntegrityError:
        return _redirect_with_flash("/vias", f"Tên Via '{name.strip()}' đã tồn tại.", "error")


@router.post("/vias/{via_id}/update")
def vias_update(
    request: Request,
    via_id: int,
    name: str = Form(...),
    uid: str = Form(""),
    n8n_credential_id: str = Form(""),
    proxy: str = Form(""),
    status: str = Form("active"),
    notes: str = Form(""),
):
    repo = ViaRepository(request.app.state.db)
    try:
        updated = repo.update(
            via_id=via_id,
            name=name,
            uid=uid,
            n8n_credential_id=n8n_credential_id,
            proxy=proxy,
            status=status,
            notes=notes,
        )
        if not updated:
            return _redirect_with_flash("/vias", "Không tìm thấy Via.", "error")
        return _redirect_with_flash("/vias", f"Đã cập nhật Via '{name.strip()}'.")
    except sqlite3.IntegrityError:
        return _redirect_with_flash("/vias", f"Tên Via '{name.strip()}' bị trùng.", "error")


@router.post("/vias/{via_id}/status", response_class=HTMLResponse)
def vias_quick_status(
    request: Request,
    via_id: int,
    status: str = Form(...),
):
    repo = ViaRepository(request.app.state.db)
    updated = repo.update_status(via_id=via_id, status=status)
    if request.headers.get("HX-Request") == "true" and updated:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="partials/via_row.html",
            context={"via": updated},
        )
    return _redirect_with_flash("/vias", "Đã cập nhật trạng thái Via.")


@router.post("/vias/{via_id}/delete")
def vias_delete(request: Request, via_id: int):
    repo = ViaRepository(request.app.state.db)
    repo.delete(via_id)
    return _redirect_with_flash("/vias", "Đã xóa Via.")


# ---------------------------------------------------------------------------
# Group Management
# ---------------------------------------------------------------------------
@router.get("/groups", response_class=HTMLResponse)
def groups_page(request: Request):
    repo = GroupRepository(request.app.state.db)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="groups.html",
        context=_base_context(request, "groups", groups=repo.list_groups()),
    )


@router.post("/groups/create")
def groups_create(
    request: Request,
    name: str = Form(...),
    slug: str = Form(""),
    description: str = Form(""),
    redirect_to: str = Form("/groups"),
):
    repo = GroupRepository(request.app.state.db)
    safe_target = redirect_to if redirect_to.startswith("/") else "/groups"
    if not name.strip():
        return _redirect_with_flash(safe_target, "Tên nhóm không được để trống.", "error")
    try:
        g = repo.create(name=name, slug=slug, description=description)
        return _redirect_with_flash(safe_target, f"Đã tạo nhóm '{g['name']}' (slug: {g['slug']}).")
    except sqlite3.IntegrityError:
        return _redirect_with_flash(safe_target, "Tên hoặc slug nhóm đã tồn tại.", "error")


@router.post("/groups/{group_id}/update")
def groups_update(
    request: Request,
    group_id: int,
    name: str = Form(...),
    slug: str = Form(""),
    description: str = Form(""),
):
    repo = GroupRepository(request.app.state.db)
    try:
        updated = repo.update(group_id=group_id, name=name, slug=slug, description=description)
        if not updated:
            return _redirect_with_flash("/groups", "Không tìm thấy nhóm.", "error")
        return _redirect_with_flash("/groups", f"Đã cập nhật nhóm '{updated['name']}'.")
    except sqlite3.IntegrityError:
        return _redirect_with_flash("/groups", "Tên hoặc slug nhóm bị trùng.", "error")


@router.post("/groups/{group_id}/delete")
def groups_delete(request: Request, group_id: int):
    repo = GroupRepository(request.app.state.db)
    repo.delete(group_id)
    return _redirect_with_flash("/groups", "Đã xóa nhóm nội dung.")


# ---------------------------------------------------------------------------
# Fanpage Management
# ---------------------------------------------------------------------------
@router.get("/pages", response_class=HTMLResponse)
def pages_page(
    request: Request,
    via_id: str = Query(""),
    group_id: str = Query(""),
    status: str = Query(""),
    q: str = Query(""),
):
    db = request.app.state.db
    page_repo = PageRepository(db)
    via_repo = ViaRepository(db)
    group_repo = GroupRepository(db)

    via_id_int = _parse_optional_int(via_id)
    group_id_int = _parse_optional_int(group_id)

    pages = page_repo.list_pages(
        via_id=via_id_int,
        group_id=group_id_int,
        status=status or None,
        search=q or None,
    )
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="pages.html",
        context=_base_context(
            request,
            "pages",
            pages=pages,
            page_stats=page_repo.stats(),
            vias=via_repo.list_vias(),
            groups=group_repo.list_groups(),
            filter_via_id=via_id,
            filter_group_id=group_id,
            filter_status=status,
            filter_q=q,
        ),
    )


@router.post("/pages/create")
def pages_create(
    request: Request,
    page_name: str = Form(...),
    page_id: str = Form(...),
    via_id: str = Form(""),
    group_id: str = Form(""),
    status: str = Form("active"),
    notes: str = Form(""),
):
    repo = PageRepository(request.app.state.db)
    if not page_name.strip() or not page_id.strip():
        return _redirect_with_flash("/pages", "Tên Page và Page ID không được để trống.", "error")
    try:
        repo.create(
            page_name=page_name,
            page_id=page_id,
            via_id=_parse_optional_int(via_id),
            group_id=_parse_optional_int(group_id),
            status=status,
            notes=notes,
        )
        return _redirect_with_flash("/pages", f"Đã thêm Page '{page_name.strip()}'.")
    except sqlite3.IntegrityError:
        return _redirect_with_flash("/pages", f"Page ID '{page_id.strip()}' đã tồn tại.", "error")


@router.post("/pages/bulk-import")
def pages_bulk_import(
    request: Request,
    raw_lines: str = Form(...),
    via_id: str = Form(""),
    group_id: str = Form(""),
    status: str = Form("active"),
    update_existing: Optional[str] = Form(None),
):
    repo = PageRepository(request.app.state.db)
    pairs = parse_bulk_pages_text(raw_lines)
    if not pairs:
        return _redirect_with_flash(
            "/pages",
            "Không đọc được dòng hợp lệ nào. Định dạng chuẩn: Tên Page <tab> Page ID.",
            "error",
        )
    summary = repo.bulk_import(
        pairs=pairs,
        via_id=_parse_optional_int(via_id),
        group_id=_parse_optional_int(group_id),
        status=status,
        update_existing=bool(update_existing),
    )
    msg = (
        f"Bulk Import hoàn tất: thêm mới {summary['inserted']}, "
        f"cập nhật {summary['updated']}, bỏ qua trùng {summary['skipped']}."
    )
    return _redirect_with_flash("/pages", msg)


@router.post("/pages/{page_pk}/update")
def pages_update(
    request: Request,
    page_pk: int,
    page_name: str = Form(...),
    page_id: str = Form(...),
    via_id: str = Form(""),
    group_id: str = Form(""),
    status: str = Form("active"),
    notes: str = Form(""),
):
    repo = PageRepository(request.app.state.db)
    try:
        updated = repo.update(
            page_pk=page_pk,
            page_name=page_name,
            page_id=page_id,
            via_id=_parse_optional_int(via_id),
            group_id=_parse_optional_int(group_id),
            status=status,
            notes=notes,
        )
        if not updated:
            return _redirect_with_flash("/pages", "Không tìm thấy Page.", "error")
        return _redirect_with_flash("/pages", f"Đã cập nhật Page '{page_name.strip()}'.")
    except sqlite3.IntegrityError:
        return _redirect_with_flash("/pages", f"Page ID '{page_id.strip()}' bị trùng.", "error")


@router.post("/pages/{page_pk}/toggle", response_class=HTMLResponse)
def pages_toggle(request: Request, page_pk: int):
    db = request.app.state.db
    page_repo = PageRepository(db)
    via_repo = ViaRepository(db)
    updated = page_repo.toggle_active_paused(page_pk)
    if request.headers.get("HX-Request") == "true" and updated:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="partials/page_row.html",
            context={"page": updated, "vias": via_repo.list_vias()},
        )
    return _redirect_with_flash("/pages", "Đã đổi trạng thái Page.")


@router.post("/pages/{page_pk}/transfer-via", response_class=HTMLResponse)
def pages_transfer_via(
    request: Request,
    page_pk: int,
    via_id: str = Form(""),
):
    db = request.app.state.db
    page_repo = PageRepository(db)
    via_repo = ViaRepository(db)
    updated = page_repo.transfer_via(page_pk, _parse_optional_int(via_id))
    if request.headers.get("HX-Request") == "true" and updated:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="partials/page_row.html",
            context={"page": updated, "vias": via_repo.list_vias()},
        )
    return _redirect_with_flash("/pages", "Đã chuyển Via cho Page.")


@router.post("/pages/{page_pk}/delete")
def pages_delete(request: Request, page_pk: int):
    repo = PageRepository(request.app.state.db)
    repo.delete(page_pk)
    return _redirect_with_flash("/pages", "Đã xóa Page.")


# ---------------------------------------------------------------------------
# Content Plan Management
# ---------------------------------------------------------------------------
@router.get("/contents", response_class=HTMLResponse)
def contents_page(
    request: Request,
    group_id: str = Query(""),
    tab: str = Query("pending"),
    status: str = Query(""),
    q: str = Query(""),
    sort: str = Query(""),
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=200),
):
    db = request.app.state.db
    group_repo = GroupRepository(db)
    content_repo = ContentRepository(db)

    groups = group_repo.list_groups()
    group_id_int = _parse_optional_int(group_id)

    # Normalize tab ('pending' | 'posted' | 'error' | 'all')
    active_tab = tab if tab in ("pending", "posted", "error", "all") else "pending"
    if status == "posted":
        active_tab = "posted"
    elif status == "error":
        active_tab = "error"
    elif status in ("scheduled", "processing") and active_tab == "posted":
        active_tab = "pending"

    tab_statuses: Optional[tuple[str, ...]] = None
    has_issues = False
    if active_tab == "error" and not status:
        has_issues = True
    elif not status:
        if active_tab == "pending":
            tab_statuses = ("scheduled", "processing", "error")
        elif active_tab == "posted":
            tab_statuses = ("posted",)

    effective_sort = sort if sort else ("posted_desc" if active_tab in ("posted", "error") else "queue")

    total_filtered = content_repo.count_contents(
        group_id=group_id_int,
        status=status or None,
        statuses=tab_statuses,
        has_issues=has_issues,
        search=q or None,
    )
    total_pages = max(1, (total_filtered + per_page - 1) // per_page)
    current_page = min(page, total_pages)
    offset = (current_page - 1) * per_page

    contents = content_repo.list_contents(
        group_id=group_id_int,
        status=status or None,
        statuses=tab_statuses,
        has_issues=has_issues,
        search=q or None,
        sort=effective_sort,
        limit=per_page,
        offset=offset,
    )

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="contents.html",
        context=_base_context(
            request,
            "contents",
            groups=groups,
            contents=contents,
            content_stats=content_repo.stats(request.app.state.settings.timezone_offset_hours),
            summary=content_repo.group_publish_summary(group_id_int),
            next_up_ids=content_repo.get_next_up_ids(group_id_int),
            filter_group_id=group_id,
            filter_tab=active_tab,
            filter_status=status,
            filter_q=q,
            filter_sort=effective_sort,
            current_page=current_page,
            per_page=per_page,
            total_filtered=total_filtered,
            total_pages=total_pages,
        ),
    )


@router.post("/contents/create")
def contents_create(
    request: Request,
    group_id: int = Form(...),
    caption: str = Form(""),
    video_url: str = Form(...),
    product_links: str = Form(""),
    status: str = Form("scheduled"),
    scheduled_at: str = Form(""),
):
    repo = ContentRepository(request.app.state.db)
    tz_offset = request.app.state.settings.timezone_offset_hours
    if not video_url.strip():
        return _redirect_with_flash(f"/contents?group_id={group_id}", "Video URL không được để trống.", "error")
    repo.create(
        group_id=group_id,
        caption=caption,
        video_url=video_url,
        product_links=product_links,
        status=status,
        scheduled_at=local_dt_to_utc_iso(scheduled_at, tz_offset),
    )
    return _redirect_with_flash(f"/contents?group_id={group_id}", "Đã thêm bài viết vào Content Plan.")


@router.post("/contents/{content_id}/update")
def contents_update(
    request: Request,
    content_id: int,
    group_id: int = Form(...),
    caption: str = Form(""),
    video_url: str = Form(...),
    product_links: str = Form(""),
    status: str = Form("scheduled"),
    scheduled_at: str = Form(""),
):
    repo = ContentRepository(request.app.state.db)
    tz_offset = request.app.state.settings.timezone_offset_hours
    updated = repo.update(
        content_id=content_id,
        group_id=group_id,
        caption=caption,
        video_url=video_url,
        product_links=product_links,
        status=status,
        scheduled_at=local_dt_to_utc_iso(scheduled_at, tz_offset),
    )
    if not updated:
        return _redirect_with_flash("/contents", "Không tìm thấy bài viết.", "error")
    return _redirect_with_flash(f"/contents?group_id={group_id}", f"Đã cập nhật bài #{content_id}.")


@router.post("/contents/{content_id}/schedule", response_class=HTMLResponse)
def contents_update_schedule(
    request: Request,
    content_id: int,
    scheduled_at: str = Form(""),
):
    repo = ContentRepository(request.app.state.db)
    tz_offset = request.app.state.settings.timezone_offset_hours
    utc_val = local_dt_to_utc_iso(scheduled_at, tz_offset)
    updated = repo.update_schedule(content_id, utc_val)
    if request.headers.get("HX-Request") == "true" and updated:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="partials/content_row.html",
            context={"item": updated, "next_up_ids": repo.get_next_up_ids(updated["group_id"])},
        )
    return _redirect_with_flash("/contents", f"Đã cập nhật lịch đăng bài #{content_id}.")


@router.post("/contents/{content_id}/prioritize")
def contents_prioritize(
    request: Request,
    content_id: int,
    group_id: str = Form(""),
    sort: str = Form("queue"),
):
    repo = ContentRepository(request.app.state.db)
    updated = repo.prioritize_next(content_id)
    target = f"/contents?sort={sort}" + (f"&group_id={group_id}" if group_id else "")
    if not updated:
        return _redirect_with_flash(target, "Không tìm thấy bài viết.", "error")
    return _redirect_with_flash(
        target,
        f"Đã đẩy bài #{content_id} lên #1 — n8n sẽ lấy bài này chạy tiếp theo!",
    )


@router.post("/contents/{content_id}/unprioritize")
def contents_unprioritize(
    request: Request,
    content_id: int,
    group_id: str = Form(""),
    sort: str = Form("queue"),
):
    repo = ContentRepository(request.app.state.db)
    repo.clear_priority(content_id)
    target = f"/contents?sort={sort}" + (f"&group_id={group_id}" if group_id else "")
    return _redirect_with_flash(target, f"Đã bỏ ghim ưu tiên bài #{content_id}.")


@router.post("/contents/bulk-paste")
def contents_bulk_paste(
    request: Request,
    raw_text: str = Form(...),
    group_ids: list[int] = Form(default=[]),
    group_id: Optional[int] = Form(default=None),
    default_status: str = Form("scheduled"),
):
    target_groups = list(dict.fromkeys([*group_ids, *([group_id] if group_id is not None else [])]))
    if not target_groups:
        return _redirect_with_flash(
            "/contents",
            "Vui lòng chọn ít nhất 1 nhóm nội dung để thêm bài.",
            "error",
        )

    rows = parse_bulk_contents_tsv(raw_text, default_status=default_status)
    redirect_url = f"/contents?group_id={target_groups[0]}" if len(target_groups) == 1 else "/contents"
    if not rows:
        return _redirect_with_flash(
            redirect_url,
            "Không đọc được dòng hợp lệ nào. Định dạng chuẩn khi dán từ Excel/Sheet: Content <TAB> URL <TAB> Link sp.",
            "error",
        )

    repo = ContentRepository(request.app.state.db)
    total_inserted = 0
    for gid in target_groups:
        total_inserted += repo.bulk_insert_csv(group_id=gid, rows=rows)

    if len(target_groups) == 1:
        msg = f"Đã dán và thêm thành công {total_inserted} bài viết vào Content Plan."
    else:
        msg = f"Đã dán và thêm {len(rows)} bài vào {len(target_groups)} nhóm (tổng {total_inserted} bài viết)."
    return _redirect_with_flash(redirect_url, msg)


@router.post("/contents/import-csv")
async def contents_import_csv(
    request: Request,
    group_id: int = Form(...),
    csv_file: UploadFile = File(...),
):
    raw_bytes = await csv_file.read()
    rows = parse_content_csv(raw_bytes)
    if not rows:
        return _redirect_with_flash(
            f"/contents?group_id={group_id}",
            "File CSV trống hoặc thiếu cột chuẩn (Content, URL, Link sp, Trạng thái).",
            "error",
        )
    repo = ContentRepository(request.app.state.db)
    count = repo.bulk_insert_csv(group_id=group_id, rows=rows)
    return _redirect_with_flash(
        f"/contents?group_id={group_id}",
        f"Đã import thành công {count} bài viết từ CSV.",
    )


@router.post("/contents/{content_id}/reset", response_class=HTMLResponse)
def contents_reset(request: Request, content_id: int):
    repo = ContentRepository(request.app.state.db)
    updated = repo.reset_to_scheduled(content_id)
    if request.headers.get("HX-Request") == "true" and updated:
        return request.app.state.templates.TemplateResponse(
            request=request,
            name="partials/content_row.html",
            context={"item": updated},
        )
    return _redirect_with_flash("/contents", f"Đã đặt lại bài #{content_id} về trạng thái scheduled.")


@router.get("/api/product-image")
def fetch_product_image_api(
    request: Request,
    url: str = Query(..., min_length=8),
    fallback: str = Query(""),
):
    return get_or_fetch_product_image(
        db=request.app.state.db,
        url=url,
        fallback_video_url=fallback,
    )


@router.get("/api/video-thumb")
def fetch_video_thumb_api(
    request: Request,
    url: str = Query(..., min_length=8),
    refresh: int = Query(0),
):
    thumbs_dir = request.app.state.settings.database_path.parent / "thumbs"
    return get_or_fetch_video_thumbnail(
        db=request.app.state.db,
        url=url,
        thumbs_dir=thumbs_dir,
        force_refresh=bool(refresh),
    )


@router.get("/media/thumbs/{filename}")
def serve_video_thumb(request: Request, filename: str):
    if not SAFE_THUMB_FILENAME_RE.match(filename):
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbs_dir = request.app.state.settings.database_path.parent / "thumbs"
    file_path = thumbs_dir / filename
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(
        path=file_path,
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@router.get("/contents/{content_id}/logs", response_class=HTMLResponse)
def contents_logs_partial(request: Request, content_id: int):
    repo = ContentRepository(request.app.state.db)
    content = repo.get_by_id(content_id)
    logs = repo.get_publish_logs(content_id)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="partials/content_logs.html",
        context={"content": content, "logs": logs},
    )


@router.post("/contents/{content_id}/delete", response_class=HTMLResponse)
def contents_delete(request: Request, content_id: int, group_id: str = Form("")):
    repo = ContentRepository(request.app.state.db)
    repo.delete(content_id)
    if request.headers.get("HX-Request") == "true":
        return HTMLResponse("")
    target = f"/contents?group_id={group_id}" if group_id else "/contents"
    return _redirect_with_flash(target, f"Đã xóa bài viết #{content_id}.")


@router.post("/contents/bulk-delete")
def contents_bulk_delete(request: Request, payload: dict = Body(...)):
    raw_ids = payload.get("ids") or []
    ids: list[int] = []
    for v in raw_ids:
        try:
            ids.append(int(v))
        except (TypeError, ValueError):
            continue
    repo = ContentRepository(request.app.state.db)
    deleted = repo.bulk_delete(ids)
    return {"ok": True, "deleted": deleted}


# ---------------------------------------------------------------------------
# Backup & Export + n8n API Docs page
# ---------------------------------------------------------------------------
@router.get("/backups/sqlite")
def download_sqlite_backup(request: Request):
    db = request.app.state.db
    data = db.create_backup_bytes()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="viaops_backup_{ts}.db"'},
    )


@router.get("/backups/export-csv")
def export_contents_csv(request: Request, group_id: str = Query("")):
    db = request.app.state.db
    content_repo = ContentRepository(db)
    group_repo = GroupRepository(db)

    gid = _parse_optional_int(group_id)
    group_slug = "all"
    if gid is not None:
        g = group_repo.get_by_id(gid)
        if g:
            group_slug = g["slug"]

    items = content_repo.list_contents(group_id=gid, limit=10000)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["ID", "Group", "Content", "URL", "Video ID", "Link sp", "Trạng thái", "Chi tiết", "Lịch đăng", "Ngày đăng"]
    )
    for item in items:
        writer.writerow(
            [
                item["id"],
                item["group_name"],
                item["caption"],
                item["video_url"],
                item["video_id"],
                item["product_links"],
                item["status"],
                item["status_detail"],
                item["scheduled_at"] or "",
                item["posted_at"] or "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="content_plan_{group_slug}_{ts}.csv"'},
    )


@router.get("/analytics", response_class=HTMLResponse)
def analytics_page(
    request: Request,
    page_id: str = Query(""),
    group_id: str = Query(""),
    days: int = Query(30, ge=0, le=365),
    trend_min: int = Query(5000, ge=0),
    only_trend: str = Query(""),
    sort: str = Query("views_desc"),
):
    db = request.app.state.db
    analytics_repo = AnalyticsRepository(db)
    page_repo = PageRepository(db)
    group_repo = GroupRepository(db)

    page_pk = _parse_optional_int(page_id)
    group_id_int = _parse_optional_int(group_id)
    min_views = trend_min if only_trend == "1" else 0

    posts = analytics_repo.list_trending_posts(
        page_pk=page_pk,
        group_id=group_id_int,
        days=days,
        min_views=min_views,
        sort=sort,
        limit=100,
    )
    leaderboard = analytics_repo.page_leaderboard(
        group_id=group_id_int,
        days=days,
        trend_threshold=trend_min,
    )
    summary = analytics_repo.summary(
        page_pk=page_pk,
        group_id=group_id_int,
        days=days,
        trend_threshold=trend_min,
    )

    return request.app.state.templates.TemplateResponse(
        request=request,
        name="analytics.html",
        context=_base_context(
            request,
            "analytics",
            posts=posts,
            leaderboard=leaderboard,
            summary=summary,
            pages=page_repo.list_pages(group_id=group_id_int),
            groups=group_repo.list_groups(),
            filter_page_id=page_id,
            filter_group_id=group_id,
            filter_days=days,
            filter_trend_min=trend_min,
            filter_only_trend=only_trend,
            filter_sort=sort,
        ),
    )


@router.post("/analytics/{publish_log_id}/metrics")
def analytics_manual_update(
    request: Request,
    publish_log_id: int,
    views: int = Form(0),
    likes: int = Form(0),
    comments: int = Form(0),
    shares: int = Form(0),
    redirect_to: str = Form("/analytics"),
):
    repo = AnalyticsRepository(request.app.state.db)
    repo.upsert_post_metrics(
        [
            {
                "publish_log_id": publish_log_id,
                "views": views,
                "likes": likes,
                "comments": comments,
                "shares": shares,
            }
        ]
    )
    safe_target = redirect_to if redirect_to.startswith("/analytics") else "/analytics"
    return _redirect_with_flash(safe_target, f"Đã cập nhật chỉ số bài đăng (Views: {views:,}).")


@router.get("/api-docs", response_class=HTMLResponse)
def n8n_api_docs_page(request: Request):
    group_repo = GroupRepository(request.app.state.db)
    settings = request.app.state.settings
    base_url = str(request.base_url).rstrip("/")
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="api_docs.html",
        context=_base_context(
            request,
            "api_docs",
            base_url=base_url,
            api_key_preview=settings.n8n_api_key[:6] + "••••••••" if len(settings.n8n_api_key) > 6 else "••••••",
            groups=group_repo.list_groups(),
        ),
    )
