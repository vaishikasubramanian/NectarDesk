"""Data-access queries for priority-based SLA policies."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.enums import TicketPriority
from app.models.sla_policy import SlaPolicy


def get_by_priority(
    db: Session,
    priority: TicketPriority | str,
    *,
    populate_existing: bool = False,
) -> SlaPolicy | None:
    """Return the configured SlaPolicy for a ticket priority, or None if missing."""
    normalized_priority = TicketPriority(priority).value
    stmt = (
        select(SlaPolicy)
        .options(selectinload(SlaPolicy.updated_by_user))
        .where(SlaPolicy.priority == normalized_priority)
    )
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return db.scalar(stmt)


def get_by_priority_for_update(
    db: Session,
    priority: TicketPriority | str,
) -> SlaPolicy | None:
    """Lock and return the SlaPolicy row for a ticket priority using FOR UPDATE."""
    normalized_priority = TicketPriority(priority).value
    stmt = (
        select(SlaPolicy)
        .options(selectinload(SlaPolicy.updated_by_user))
        .where(SlaPolicy.priority == normalized_priority)
        .with_for_update()
    )
    return db.scalar(stmt)


def list_all(db: Session) -> list[SlaPolicy]:
    """Return all configured SLA policies ordered from tightest target to broadest."""
    stmt = (
        select(SlaPolicy)
        .options(selectinload(SlaPolicy.updated_by_user))
        .order_by(
            SlaPolicy.first_response_minutes.asc(),
            SlaPolicy.id.asc(),
        )
    )
    return list(db.scalars(stmt).all())


def update_targets(
    db: Session,
    policy: SlaPolicy,
    *,
    first_response_minutes: int,
    resolution_minutes: int,
    updated_by_user_id: int,
    updated_at: datetime,
) -> SlaPolicy:
    """Update SLA target minutes and audit metadata on a policy and flush without committing."""
    if first_response_minutes < 1:
        raise ValueError("first_response_minutes must be at least 1.")
    if resolution_minutes < first_response_minutes:
        raise ValueError("resolution_minutes must be >= first_response_minutes.")

    policy.first_response_minutes = first_response_minutes
    policy.resolution_minutes = resolution_minutes
    policy.updated_by_user_id = updated_by_user_id
    policy.updated_at = updated_at
    db.flush()
    return policy
