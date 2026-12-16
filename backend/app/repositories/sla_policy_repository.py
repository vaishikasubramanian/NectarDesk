"""Data-access queries for priority-based SLA policies."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import TicketPriority
from app.models.sla_policy import SlaPolicy


def get_by_priority(
    db: Session,
    priority: TicketPriority | str,
) -> SlaPolicy | None:
    """Return the configured SlaPolicy for a ticket priority, or None if missing."""
    normalized_priority = TicketPriority(priority).value
    stmt = select(SlaPolicy).where(SlaPolicy.priority == normalized_priority)
    return db.scalar(stmt)


def list_all(db: Session) -> list[SlaPolicy]:
    """Return all configured SLA policies ordered from tightest target to broadest."""
    stmt = select(SlaPolicy).order_by(
        SlaPolicy.first_response_minutes.asc(),
        SlaPolicy.id.asc(),
    )
    return list(db.scalars(stmt).all())
