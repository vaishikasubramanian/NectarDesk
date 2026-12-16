"""Data-access queries and history helpers for TicketAssignment records."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.enums import AssignmentType
from app.models.ticket_assignment import TicketAssignment


def get_active_for_ticket(
    db: Session,
    ticket_id: int,
) -> TicketAssignment | None:
    """Return the currently active (ended_at IS NULL) assignment for a ticket."""
    stmt = select(TicketAssignment).where(
        TicketAssignment.ticket_id == ticket_id,
        TicketAssignment.ended_at.is_(None),
    )
    return db.scalar(stmt)


def close_active_for_ticket(
    db: Session,
    ticket_id: int,
    *,
    ended_at: datetime,
) -> TicketAssignment | None:
    """Close and flush the active assignment so uq_ticket_active_assignment is cleared."""
    active = get_active_for_ticket(db, ticket_id)
    if active is None:
        return None
    if ended_at < active.assigned_at:
        raise ValueError("Assignment ended_at cannot precede assigned_at.")

    active.ended_at = ended_at
    db.flush()
    return active


def create(
    db: Session,
    *,
    ticket_id: int,
    assigned_to_id: int,
    assigned_by_user_id: int | None,
    assignment_type: AssignmentType | str,
    assigned_at: datetime,
) -> TicketAssignment:
    """Insert a new active TicketAssignment row and flush without committing."""
    assignment = TicketAssignment(
        ticket_id=ticket_id,
        assigned_to_id=assigned_to_id,
        assigned_by_user_id=assigned_by_user_id,
        assignment_type=AssignmentType(assignment_type).value,
        assigned_at=assigned_at,
        ended_at=None,
    )
    db.add(assignment)
    db.flush()
    return assignment


def list_for_ticket(
    db: Session,
    ticket_id: int,
) -> list[TicketAssignment]:
    """Return chronological assignment history for a ticket."""
    stmt = (
        select(TicketAssignment)
        .options(
            selectinload(TicketAssignment.assigned_to_user),
            selectinload(TicketAssignment.assigned_by_user),
        )
        .where(TicketAssignment.ticket_id == ticket_id)
        .order_by(TicketAssignment.assigned_at.asc(), TicketAssignment.id.asc())
    )
    return list(db.scalars(stmt).all())
