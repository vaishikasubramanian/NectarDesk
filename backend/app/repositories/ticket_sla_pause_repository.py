"""Data-access queries for TicketSlaPause interval tracking."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket_sla_pause import TicketSlaPause


def get_active_for_ticket(
    db: Session,
    ticket_id: int,
) -> TicketSlaPause | None:
    """Return the currently open (resumed_at IS NULL) SLA pause interval for a ticket."""
    stmt = select(TicketSlaPause).where(
        TicketSlaPause.ticket_id == ticket_id,
        TicketSlaPause.resumed_at.is_(None),
    )
    return db.scalar(stmt)


def create_pause(
    db: Session,
    *,
    ticket_id: int,
    paused_at: datetime,
    paused_by_user_id: int | None,
    created_at: datetime | None = None,
) -> TicketSlaPause:
    """Insert an open SLA pause interval and flush without committing."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at

    pause = TicketSlaPause(
        ticket_id=ticket_id,
        paused_at=paused_at,
        resumed_at=None,
        duration_seconds=None,
        paused_by_user_id=paused_by_user_id,
        resumed_by_user_id=None,
        **timestamp_kwargs,
    )
    db.add(pause)
    db.flush()
    return pause


def close_active_pause(
    db: Session,
    *,
    ticket_id: int,
    resumed_at: datetime,
    resumed_by_user_id: int | None,
) -> TicketSlaPause | None:
    """Close and flush the active SLA pause while explicitly rejecting reversed timestamps."""
    active = get_active_for_ticket(db, ticket_id)
    if active is None:
        return None
    if resumed_at < active.paused_at:
        raise ValueError("SLA pause resumed_at cannot precede paused_at.")

    elapsed_seconds = int((resumed_at - active.paused_at).total_seconds())
    active.resumed_at = resumed_at
    active.resumed_by_user_id = resumed_by_user_id
    active.duration_seconds = elapsed_seconds
    db.flush()
    return active


def list_for_ticket(
    db: Session,
    ticket_id: int,
) -> list[TicketSlaPause]:
    """Return chronological SLA pause intervals for a ticket."""
    stmt = (
        select(TicketSlaPause)
        .options(
            selectinload(TicketSlaPause.paused_by_user),
            selectinload(TicketSlaPause.resumed_by_user),
        )
        .where(TicketSlaPause.ticket_id == ticket_id)
        .order_by(TicketSlaPause.paused_at.asc(), TicketSlaPause.id.asc())
    )
    return list(db.scalars(stmt).all())
