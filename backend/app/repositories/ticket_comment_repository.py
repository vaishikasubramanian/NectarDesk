"""Data-access queries for chronological TicketComment and internal-note threads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, selectinload

from app.models.enums import TicketStatus, UserRole
from app.models.ticket import Ticket
from app.models.ticket_comment import TicketComment
from app.models.user import User
from app.repositories.common import paginate_select


def create(
    db: Session,
    *,
    ticket_id: int,
    author_id: int,
    body: str,
    is_internal: bool = False,
    created_at: datetime | None = None,
) -> TicketComment:
    """Insert a public comment or internal note and flush without committing."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at
        timestamp_kwargs["updated_at"] = created_at

    comment = TicketComment(
        ticket_id=ticket_id,
        author_id=author_id,
        body=body,
        is_internal=is_internal,
        **timestamp_kwargs,
    )
    db.add(comment)
    db.flush()
    return comment


def list_for_ticket(
    db: Session,
    ticket_id: int,
    *,
    include_internal: bool,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[TicketComment], int]:
    """Return paginated chronological comments for a ticket with SQL internal isolation."""
    if limit < 1 or limit > 100:
        raise ValueError("Comment pagination limit must be between 1 and 100.")
    if offset < 0:
        raise ValueError("Comment pagination offset must be non-negative.")

    stmt = (
        select(TicketComment)
        .options(selectinload(TicketComment.author))
        .where(TicketComment.ticket_id == ticket_id)
    )
    if not include_internal:
        stmt = stmt.where(TicketComment.is_internal.is_(False))

    stmt = stmt.order_by(TicketComment.created_at.asc(), TicketComment.id.asc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


def get_latest_customer_public_comment(
    db: Session,
    ticket_id: int,
) -> TicketComment | None:
    """Return the most recent non-internal comment authored by a Customer for a ticket."""
    stmt = (
        select(TicketComment)
        .join(TicketComment.author)
        .options(selectinload(TicketComment.author))
        .where(
            TicketComment.ticket_id == ticket_id,
            TicketComment.is_internal.is_(False),
            User.role == UserRole.CUSTOMER.value,
        )
        .order_by(TicketComment.created_at.desc(), TicketComment.id.desc())
        .limit(1)
    )
    return db.scalar(stmt)


def list_same_company_resolved_public_staff_resolutions(
    db: Session,
    *,
    company_id: int,
    exclude_ticket_id: int,
    limit: int = 100,
) -> list[dict]:
    """Fetch bounded resolved/closed same-company tickets paired with latest public staff reply.

    Enforces company isolation, Resolved/Closed lifecycle filter, public comment filter
    (is_internal=False), and staff authorship directly in SQL.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1.")

    staff_roles = (
        UserRole.SUPPORT_AGENT.value,
        UserRole.TEAM_LEAD.value,
        UserRole.ADMIN.value,
    )
    resolved_statuses = (TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value)

    latest_per_ticket = (
        select(
            Ticket.id.label("ticket_id"),
            Ticket.title.label("title"),
            Ticket.description.label("description"),
            Ticket.category.label("category"),
            Ticket.status.label("status"),
            Ticket.resolved_at.label("resolved_at"),
            TicketComment.body.label("public_resolution_reply"),
        )
        .join(TicketComment, TicketComment.ticket_id == Ticket.id)
        .join(User, User.id == TicketComment.author_id)
        .where(
            Ticket.company_id == company_id,
            Ticket.id != exclude_ticket_id,
            Ticket.status.in_(resolved_statuses),
            TicketComment.is_internal.is_(False),
            User.role.in_(staff_roles),
        )
        .ext(postgresql.distinct_on(Ticket.id))
        .order_by(
            Ticket.id.asc(),
            TicketComment.created_at.desc(),
            TicketComment.id.desc(),
        )
        .subquery()
    )

    stmt = (
        select(latest_per_ticket)
        .order_by(
            latest_per_ticket.c.resolved_at.desc(),
            latest_per_ticket.c.ticket_id.desc(),
        )
        .limit(limit)
    )
    return [dict(row) for row in db.execute(stmt).mappings().all()]
