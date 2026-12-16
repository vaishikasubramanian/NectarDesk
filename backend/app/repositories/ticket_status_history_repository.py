"""Data-access queries for TicketStatusHistory audit entries."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.enums import StatusChangeSource, TicketStatus
from app.models.ticket_status_history import TicketStatusHistory


def create(
    db: Session,
    *,
    ticket_id: int,
    from_status: TicketStatus | str | None,
    to_status: TicketStatus | str,
    changed_by_user_id: int | None,
    change_source: StatusChangeSource | str,
    note: str | None = None,
    created_at: datetime | None = None,
) -> TicketStatusHistory:
    """Insert a TicketStatusHistory entry with validated enums and flush."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at

    entry = TicketStatusHistory(
        ticket_id=ticket_id,
        from_status=(
            TicketStatus(from_status).value if from_status is not None else None
        ),
        to_status=TicketStatus(to_status).value,
        changed_by_user_id=changed_by_user_id,
        change_source=StatusChangeSource(change_source).value,
        note=note,
        **timestamp_kwargs,
    )
    db.add(entry)
    db.flush()
    return entry


def list_for_ticket(
    db: Session,
    ticket_id: int,
) -> list[TicketStatusHistory]:
    """Return chronological status history entries for a ticket."""
    stmt = (
        select(TicketStatusHistory)
        .options(selectinload(TicketStatusHistory.changed_by_user))
        .where(TicketStatusHistory.ticket_id == ticket_id)
        .order_by(TicketStatusHistory.created_at.asc(), TicketStatusHistory.id.asc())
    )
    return list(db.scalars(stmt).all())
