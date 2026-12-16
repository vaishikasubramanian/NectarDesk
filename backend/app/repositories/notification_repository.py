"""Data-access helpers for in-app notifications with PostgreSQL deduplication."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.enums import NotificationEventType
from app.models.notification import Notification


def create(
    db: Session,
    *,
    recipient_user_id: int,
    ticket_id: int,
    event_type: NotificationEventType | str,
    title: str,
    message: str,
    dedup_key: str | None = None,
    created_at: datetime | None = None,
) -> Notification:
    """Insert an unread in-app notification row and flush without committing."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at

    notification = Notification(
        recipient_user_id=recipient_user_id,
        ticket_id=ticket_id,
        event_type=NotificationEventType(event_type).value,
        title=title,
        message=message,
        dedup_key=dedup_key,
        is_read=False,
        read_at=None,
        **timestamp_kwargs,
    )
    db.add(notification)
    db.flush()
    return notification


def create_deduplicated(
    db: Session,
    *,
    recipient_user_id: int,
    ticket_id: int,
    event_type: NotificationEventType | str,
    title: str,
    message: str,
    dedup_key: str,
    created_at: datetime | None = None,
) -> bool:
    """Insert an unread notification iff dedup_key does not already exist.

    Uses PostgreSQL ON CONFLICT DO NOTHING targeting partial unique index
    uq_notifications_dedup_key (dedup_key WHERE dedup_key IS NOT NULL) so duplicates
    never abort the enclosing transaction. Returns True when inserted, False otherwise.
    """
    if not dedup_key or not dedup_key.strip():
        raise ValueError("dedup_key must be non-empty for deduplicated notification inserts.")

    values: dict[str, Any] = {
        "recipient_user_id": recipient_user_id,
        "ticket_id": ticket_id,
        "event_type": NotificationEventType(event_type).value,
        "title": title,
        "message": message,
        "dedup_key": dedup_key,
        "is_read": False,
        "read_at": None,
    }
    if created_at is not None:
        values["created_at"] = created_at

    stmt = (
        pg_insert(Notification)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=["dedup_key"],
            index_where=text("dedup_key IS NOT NULL"),
        )
        .returning(Notification.id)
    )
    inserted_id = db.scalar(stmt)
    return inserted_id is not None
