"""REST API endpoints for n8n integration (X-API-Key authenticated)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.auth import require_n8n_api_key
from app.repositories.analytics import AnalyticsRepository
from app.repositories.contents import ContentRepository
from app.repositories.pages import PageRepository
from app.repositories.vias import ViaRepository
from app.schemas import PostMetricsBatchPayload, PublishResultPayload, ViaStatusUpdatePayload

router = APIRouter(
    prefix="/api/n8n",
    tags=["n8n"],
    dependencies=[Depends(require_n8n_api_key)],
)


@router.get("/next-content")
def get_next_content(
    request: Request,
    group: str = Query(..., description="Group slug, e.g. 'pet' or 'home-decor'"),
    limit: int = Query(1, ge=1, le=20),
    lock: bool = Query(True, description="Lock matched contents to 'processing' to prevent duplicate runs"),
    ignore_schedule: bool = Query(False, description="Ignore future scheduled_at check"),
):
    repo = ContentRepository(request.app.state.db)
    data = repo.fetch_next_content_for_n8n(
        group_slug=group,
        limit=limit,
        lock=lock,
        ignore_schedule=ignore_schedule,
    )
    if data is None:
        raise HTTPException(status_code=404, detail=f"Group '{group}' not found")
    return data


@router.post("/publish-result")
def post_publish_result(request: Request, payload: PublishResultPayload):
    repo = ContentRepository(request.app.state.db)
    result = repo.record_publish_result(
        content_id=payload.content_id,
        status=payload.status,
        status_detail=payload.status_detail,
        results=[item.model_dump() for item in payload.results],
    )
    if result is None:
        raise HTTPException(status_code=404, detail=f"Content ID {payload.content_id} not found")
    return {"ok": True, **result}


@router.get("/pages")
def list_pages_for_n8n(
    request: Request,
    via: Optional[str] = Query(None, description="Via name or numeric ID"),
    group: Optional[str] = Query(None, description="Group slug or numeric ID"),
    status: str = Query("active", description="Page status: active, paused, die, or all"),
):
    repo = PageRepository(request.app.state.db)
    status_filter = None if status == "all" else status
    pages = repo.list_pages(
        via_name=via,
        group_slug=group,
        status=status_filter,
    )
    return {
        "count": len(pages),
        "pages": [
            {
                "id": p["id"],
                "page_id": p["page_id"],
                "page_name": p["page_name"],
                "status": p["status"],
                "group_id": p["group_id"],
                "group_name": p["group_name"] or "",
                "group_slug": p["group_slug"] or "",
                "via_id": p["via_id"],
                "via_name": p["via_name"] or "",
                "via_uid": p["via_uid"] or "",
                "n8n_credential_id": p["n8n_credential_id"] or "",
                "proxy": p["proxy"] or "",
                "via_status": p["via_status"] or "",
            }
            for p in pages
        ],
    }


@router.patch("/vias/{via_identifier}/status")
def patch_via_status(
    request: Request,
    via_identifier: str,
    payload: ViaStatusUpdatePayload,
):
    repo = ViaRepository(request.app.state.db)
    via = repo.get_by_id_or_name(via_identifier)
    if not via:
        raise HTTPException(status_code=404, detail=f"Via '{via_identifier}' not found")

    updated = repo.update_status(
        via_id=via["id"],
        status=payload.status,
        notes=payload.notes,
        append_note=payload.append_note,
    )
    return {"ok": True, "via": updated}


@router.get("/posts-for-metrics")
def list_posts_for_metrics(
    request: Request,
    via: Optional[str] = Query(None, description="Via name or numeric ID"),
    group: Optional[str] = Query(None, description="Group slug or numeric ID"),
    page_id: Optional[str] = Query(None, description="Facebook Page ID"),
    days: int = Query(30, ge=0, le=365, description="Lookback window in days (0 = all time)"),
    limit: int = Query(200, ge=1, le=1000),
):
    repo = AnalyticsRepository(request.app.state.db)
    posts = repo.list_posts_for_n8n_metrics(
        via_name=via,
        group_slug=group,
        fb_page_id=page_id,
        days=days,
        limit=limit,
    )
    return {"count": len(posts), "posts": posts}


@router.post("/post-metrics")
def update_post_metrics(request: Request, payload: PostMetricsBatchPayload):
    repo = AnalyticsRepository(request.app.state.db)
    result = repo.upsert_post_metrics([item.model_dump() for item in payload.items])
    return {"ok": True, **result}
