"""Data-access helpers for in-app notifications with PostgreSQL deduplication."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.enums import NotificationEventType
from app.models.notification import Notification
from app.repositories.common import paginate_select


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


def get_by_id(db: Session, notification_id: int) -> Notification | None:
    """Return a single Notification by primary key, or None if not found."""
    stmt = select(Notification).where(Notification.id == notification_id)
    return db.scalar(stmt)


def list_for_recipient(
    db: Session,
    recipient_user_id: int,
    *,
    unread_only: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Notification], int]:
    """Return paginated notifications for a specific recipient ordered newest-first."""
    if limit < 1 or limit > 100:
        raise ValueError("Notification pagination limit must be between 1 and 100.")
    if offset < 0:
        raise ValueError("Notification pagination offset must be non-negative.")

    stmt = select(Notification).where(
        Notification.recipient_user_id == recipient_user_id
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))

    stmt = stmt.order_by(Notification.created_at.desc(), Notification.id.desc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


def count_unread(db: Session, recipient_user_id: int) -> int:
    """Return the exact unread notification count for a recipient."""
    stmt = select(func.count(Notification.id)).where(
        Notification.recipient_user_id == recipient_user_id,
        Notification.is_read.is_(False),
    )
    return int(db.scalar(stmt) or 0)


def mark_read(
    db: Session,
    notification: Notification,
    *,
    read_at: datetime,
) -> bool:
    """Mark one unread notification as read idempotently and flush without committing."""
    if notification.is_read:
        return False

    notification.is_read = True
    notification.read_at = read_at
    db.flush()
    return True


def mark_all_read(
    db: Session,
    *,
    recipient_user_id: int,
    read_at: datetime,
) -> int:
    """Mark all unread notifications for a recipient as read and return updated row count."""
    stmt = (
        update(Notification)
        .where(
            Notification.recipient_user_id == recipient_user_id,
            Notification.is_read.is_(False),
        )
        .values(is_read=True, read_at=read_at)
    )
    result = db.execute(stmt)
    db.flush()
    return int(result.rowcount or 0)
