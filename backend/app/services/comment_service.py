"""Business services for public ticket comments and private staff internal notes."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.models.enums import StatusChangeSource, TicketStatus, UserRole
from app.models.ticket_comment import TicketComment
from app.models.user import User
from app.repositories import (
    ticket_comment_repository,
    ticket_repository,
    ticket_status_history_repository,
)
from app.schemas.comment import (
    CustomerCommentCreateRequest,
    PublicCommentResponse,
    TicketCommentCreateRequest,
    TicketCommentResponse,
)
from app.schemas.common import PaginatedResponse, PaginationParams
from app.services import notification_service, sla_service, ticket_service

logger = logging.getLogger(__name__)


def add_comment(
    db: Session,
    ticket_id: int,
    payload: CustomerCommentCreateRequest | TicketCommentCreateRequest,
    *,
    acting_user: User,
) -> PublicCommentResponse | TicketCommentResponse:
    """Create a public comment or internal note with SLA/status side effects."""
    is_internal = bool(getattr(payload, "is_internal", False))
    if acting_user.role == UserRole.CUSTOMER.value and is_internal:
        raise ForbiddenError(
            "Customers cannot create private internal notes.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        ticket = ticket_repository.get_by_id_for_update(
            db,
            ticket_id,
            with_relations=True,
        )
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        ticket_service.assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        ticket_service.auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Comments cannot be added to a Closed ticket.",
                code="TICKET_CLOSED",
            )

        if (
            acting_user.role == UserRole.CUSTOMER.value
            and ticket.status == TicketStatus.RESOLVED.value
        ):
            db.rollback()
            raise BusinessRuleError(
                "Reopen this resolved ticket before adding a comment.",
                code="TICKET_RESOLVED_REOPEN_REQUIRED",
            )

        if (
            acting_user.role == UserRole.CUSTOMER.value
            and not is_internal
            and ticket.status == TicketStatus.WAITING_ON_CUSTOMER.value
        ):
            resume_updates = sla_service.resume_sla_in_tx(
                db,
                ticket,
                resumed_at=now,
                resumed_by_user_id=None,
            )
            updated = ticket_repository.update_with_version(
                db,
                ticket_id=ticket.id,
                expected_version=ticket.version,
                values={
                    "status": TicketStatus.IN_PROGRESS.value,
                    **resume_updates,
                },
                updated_at=now,
            )
            if not updated:
                db.rollback()
                raise ConflictError(
                    "Ticket has been modified by another user. Reload and retry.",
                    code="STALE_VERSION",
                )
            ticket_status_history_repository.create(
                db,
                ticket_id=ticket.id,
                from_status=TicketStatus.WAITING_ON_CUSTOMER,
                to_status=TicketStatus.IN_PROGRESS,
                changed_by_user_id=None,
                change_source=StatusChangeSource.SYSTEM_CUSTOMER_REPLY,
                note="Customer replied while Waiting on Customer",
                created_at=now,
            )
            ticket = (
                ticket_repository.get_by_id(
                    db,
                    ticket.id,
                    with_relations=True,
                    populate_existing=True,
                )
                or ticket
            )
        elif (
            acting_user.role != UserRole.CUSTOMER.value
            and not is_internal
            and ticket.first_responded_at is None
        ):
            updated = ticket_repository.update_with_version(
                db,
                ticket_id=ticket.id,
                expected_version=ticket.version,
                values={"first_responded_at": now},
                updated_at=now,
            )
            if not updated:
                db.rollback()
                raise ConflictError(
                    "Ticket has been modified by another user. Reload and retry.",
                    code="STALE_VERSION",
                )
            ticket = (
                ticket_repository.get_by_id(
                    db,
                    ticket.id,
                    with_relations=True,
                    populate_existing=True,
                )
                or ticket
            )

        comment = ticket_comment_repository.create(
            db,
            ticket_id=ticket.id,
            author_id=acting_user.id,
            body=payload.body,
            is_internal=is_internal,
            created_at=now,
        )

        if not is_internal:
            notification_service.notify_ticket_reply_in_tx(
                db,
                ticket,
                author=acting_user,
                comment_id=comment.id,
                now=now,
            )

        if (
            acting_user.role == UserRole.CUSTOMER.value
            and not is_internal
            and not ticket.ai_sentiment_reviewed
        ):
            sent_label, sent_score, sent_urgent, _, _ = (
                ticket_service.analyze_sentiment_safely(payload.body)
            )
            if sent_label is not None:
                # Isolate secondary AI metadata write so a DB error rolls back only the savepoint
                # and never discards the Customer's comment, SLA resume, or notifications.
                try:
                    with db.begin_nested():
                        ticket_repository.update_ai_sentiment_metadata(
                            db,
                            ticket_id=ticket.id,
                            values={
                                "ai_sentiment_label": sent_label,
                                "ai_sentiment_score": sent_score,
                                "is_urgent_or_angry": sent_urgent,
                            },
                        )
                except SQLAlchemyError as exc:
                    logger.warning(
                        "Secondary sentiment metadata update failed safely for ticket_id=%s (%s)",
                        ticket.id,
                        type(exc).__name__,
                    )

        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded_comment = db.scalar(
        select(TicketComment)
        .options(selectinload(TicketComment.author))
        .where(TicketComment.id == comment.id)
    )
    if reloaded_comment is None:
        raise NotFoundError("Comment not found.")

    if acting_user.role == UserRole.CUSTOMER.value:
        return PublicCommentResponse.model_validate(reloaded_comment)
    return TicketCommentResponse.model_validate(reloaded_comment)


def list_comments(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
    limit: int = 50,
    offset: int = 0,
) -> PaginatedResponse[PublicCommentResponse] | PaginatedResponse[TicketCommentResponse]:
    """List chronological ticket comments while hiding internal notes from Customers."""
    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=True)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    ticket_service.assert_ticket_access(db, ticket, acting_user)

    pagination = PaginationParams(limit=limit, offset=offset)
    include_internal = acting_user.role != UserRole.CUSTOMER.value
    items, total = ticket_comment_repository.list_for_ticket(
        db,
        ticket.id,
        include_internal=include_internal,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    if include_internal:
        return PaginatedResponse[TicketCommentResponse](
            items=[TicketCommentResponse.model_validate(item) for item in items],
            total=total,
            limit=pagination.limit,
            offset=pagination.offset,
        )
    return PaginatedResponse[PublicCommentResponse](
        items=[PublicCommentResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )
