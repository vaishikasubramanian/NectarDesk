"""Pydantic v2 schemas for Ticket comments and internal-note privacy isolation."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import UserRole
from app.schemas.auth import TrimmedStr


class CustomerCommentCreateRequest(BaseModel):
    """Customer-safe comment payload (forbids is_internal and server-managed fields)."""

    model_config = ConfigDict(extra="forbid")

    body: TrimmedStr = Field(..., min_length=1, max_length=5000)


class TicketCommentCreateRequest(CustomerCommentCreateRequest):
    """Comment/internal-note payload supporting staff private internal notes."""

    is_internal: bool = False


class CommentAuthorSummary(BaseModel):
    """Minimal safe author summary embedded in ticket comment responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    role: UserRole


class PublicCommentResponse(BaseModel):
    """Customer-safe public comment response rejecting is_internal=True at serialization."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    author_id: int
    author: CommentAuthorSummary | None = None
    body: str
    is_internal: Literal[False]
    created_at: datetime
    updated_at: datetime


class TicketCommentResponse(BaseModel):
    """Internal staff comment response including both public comments and internal notes."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    author_id: int
    author: CommentAuthorSummary | None = None
    body: str
    is_internal: bool
    created_at: datetime
    updated_at: datetime
