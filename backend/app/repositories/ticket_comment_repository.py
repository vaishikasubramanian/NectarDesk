"""Data-access queries for chronological TicketComment and internal-note threads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket_comment import TicketComment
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
