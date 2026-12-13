"""Pydantic schemas for n8n REST API endpoints."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class PagePublishResultItem(BaseModel):
    page_id: str = Field(..., description="Facebook Page ID or internal page ID")
    status: Literal["success", "failed"]
    post_url: str = ""
    error_message: str = ""


class PublishResultPayload(BaseModel):
    content_id: int
    status: Optional[Literal["posted", "error", "processing", "scheduled"]] = None
    status_detail: Optional[str] = None
    results: list[PagePublishResultItem] = Field(default_factory=list)


class ViaStatusUpdatePayload(BaseModel):
    status: Literal["active", "checkpoint", "disabled"]
    notes: Optional[str] = None
    append_note: bool = True
