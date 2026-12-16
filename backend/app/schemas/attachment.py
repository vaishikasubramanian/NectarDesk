"""Pydantic v2 schemas for TicketAttachment metadata responses without exposing storage keys."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import UserRole


class AttachmentUploadMetadata(BaseModel):
    """Optional multipart metadata associated with an attachment upload."""

    model_config = ConfigDict(extra="forbid")

    comment_id: int | None = Field(default=None, gt=0)


class AttachmentUploaderSummary(BaseModel):
    """Minimal safe uploader summary embedded in attachment metadata responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    role: UserRole


class AttachmentResponse(BaseModel):
    """Public/staff-safe attachment metadata omitting stored_filename and server paths."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    comment_id: int | None
    uploaded_by_user_id: int
    uploaded_by_user: AttachmentUploaderSummary | None = None
    original_filename: str
    content_type: str
    file_size_bytes: int
    created_at: datetime
