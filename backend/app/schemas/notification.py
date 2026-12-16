"""Pydantic v2 schemas for user in-app notification feeds and read-state actions."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import NotificationEventType


class NotificationResponse(BaseModel):
    """User-facing in-app notification payload omitting internal deduplication keys."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    recipient_user_id: int
    ticket_id: int
    event_type: NotificationEventType
    title: str
    message: str
    is_read: bool
    read_at: datetime | None
    created_at: datetime


class NotificationUnreadCountResponse(BaseModel):
    """Unread in-app notification counter response."""

    unread_count: int = Field(..., ge=0)


class NotificationMarkAllReadResponse(BaseModel):
    """Result payload reporting how many unread notifications were marked read."""

    marked_count: int = Field(..., ge=0)
