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


class PostMetricItem(BaseModel):
    publish_log_id: Optional[int] = None
    fb_post_id: str = ""
    post_url: str = ""
    page_id: str = ""
    views: int = Field(0, ge=0)
    likes: int = Field(0, ge=0)
    comments: int = Field(0, ge=0)
    shares: int = Field(0, ge=0)


class PostMetricsBatchPayload(BaseModel):
    items: list[PostMetricItem] = Field(default_factory=list)
