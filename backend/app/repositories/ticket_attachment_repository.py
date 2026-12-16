"""Data-access queries for TicketAttachment metadata with internal-comment isolation."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.ticket_attachment import TicketAttachment
from app.models.ticket_comment import TicketComment
from app.repositories.common import paginate_select


def create(
    db: Session,
    *,
    ticket_id: int,
    comment_id: int | None,
    uploaded_by_user_id: int,
    original_filename: str,
    stored_filename: str,
    content_type: str,
    file_size_bytes: int,
    created_at: datetime | None = None,
) -> TicketAttachment:
    """Insert a TicketAttachment metadata row and flush without committing."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at

    attachment = TicketAttachment(
        ticket_id=ticket_id,
        comment_id=comment_id,
        uploaded_by_user_id=uploaded_by_user_id,
        original_filename=original_filename,
        stored_filename=stored_filename,
        content_type=content_type,
        file_size_bytes=file_size_bytes,
        **timestamp_kwargs,
    )
    db.add(attachment)
    db.flush()
    return attachment


def get_by_id(
    db: Session,
    attachment_id: int,
    *,
    with_relations: bool = False,
) -> TicketAttachment | None:
    """Return a TicketAttachment by primary key, optionally loading ticket, comment, and uploader."""
    stmt = select(TicketAttachment).where(TicketAttachment.id == attachment_id)
    if with_relations:
        stmt = stmt.options(
            selectinload(TicketAttachment.ticket),
            selectinload(TicketAttachment.comment),
            selectinload(TicketAttachment.uploaded_by_user),
        )
    return db.scalar(stmt)


def list_for_ticket(
    db: Session,
    ticket_id: int,
    *,
    include_internal: bool,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[TicketAttachment], int]:
    """Return paginated attachments for a ticket, excluding internal-note files when needed."""
    if limit < 1 or limit > 100:
        raise ValueError("Attachment pagination limit must be between 1 and 100.")
    if offset < 0:
        raise ValueError("Attachment pagination offset must be non-negative.")

    stmt = (
        select(TicketAttachment)
        .options(selectinload(TicketAttachment.uploaded_by_user))
        .where(TicketAttachment.ticket_id == ticket_id)
    )
    if not include_internal:
        stmt = stmt.outerjoin(
            TicketComment,
            TicketAttachment.comment_id == TicketComment.id,
        ).where(
            or_(
                TicketAttachment.comment_id.is_(None),
                TicketComment.is_internal.is_(False),
            )
        )

    stmt = stmt.order_by(TicketAttachment.created_at.asc(), TicketAttachment.id.asc())
    return paginate_select(db, stmt, limit=limit, offset=offset)
