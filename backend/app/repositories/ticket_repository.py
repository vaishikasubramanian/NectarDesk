"""Data-access queries and optimistic-concurrency updates for Ticket records."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.enums import (
    AiClassificationSource,
    SentimentLabel,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from app.models.ticket import Ticket
from app.repositories.common import escape_like_term, paginate_select

# Explicit allowlist protecting id, company_id, contact_id, created_by_user_id,
# version, sla_started_at, created_at, and updated_at from accidental overwrite.
_PERMITTED_VERSIONED_UPDATE_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "description",
        "category",
        "priority",
        "assigned_to_id",
        "status",
        "sla_policy_id",
        "first_response_target_minutes",
        "resolution_target_minutes",
        "first_response_due_at",
        "resolution_due_at",
        "sla_paused_at",
        "waiting_paused_seconds",
        "resolved_paused_seconds",
        "first_responded_at",
        "first_response_breached_at",
        "resolution_breached_at",
        "first_response_breach_notified_at",
        "resolution_breach_notified_at",
        "escalated_at",
        "resolved_at",
        "closed_at",
        "ai_predicted_category",
        "ai_predicted_priority",
        "ai_category_confidence",
        "ai_priority_confidence",
        "ai_classification_source",
        "ai_priority_classification_source",
        "ai_sentiment_label",
        "ai_sentiment_score",
        "is_urgent_or_angry",
        "ai_category_reviewed",
        "ai_priority_reviewed",
        "ai_category_overridden",
        "ai_priority_overridden",
        "ai_sentiment_reviewed",
        "ai_sentiment_overridden",
    }
)

_PERMITTED_BREACH_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "first_response_breached_at",
        "resolution_breached_at",
        "first_response_breach_notified_at",
        "resolution_breach_notified_at",
        "escalated_at",
    }
)

_PERMITTED_SENTIMENT_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "ai_sentiment_label",
        "ai_sentiment_score",
        "is_urgent_or_angry",
    }
)


def _apply_relation_loads(stmt: Any) -> Any:
    """Attach safe selectinload options for Ticket summary and detail serialization."""
    return stmt.options(
        selectinload(Ticket.company),
        selectinload(Ticket.contact),
        selectinload(Ticket.created_by_user),
        selectinload(Ticket.assigned_to_user),
        selectinload(Ticket.sla_policy),
    )


def create(
    db: Session,
    *,
    company_id: int,
    contact_id: int,
    created_by_user_id: int,
    assigned_to_id: int | None,
    sla_policy_id: int | None,
    title: str,
    description: str,
    category: TicketCategory | str,
    priority: TicketPriority | str,
    status: TicketStatus | str,
    sla_started_at: datetime,
    first_response_target_minutes: int,
    resolution_target_minutes: int,
    first_response_due_at: datetime,
    resolution_due_at: datetime,
    sla_paused_at: datetime | None = None,
    created_at: datetime | None = None,
    ai_predicted_category: TicketCategory | str | None = None,
    ai_category_confidence: float | None = None,
    ai_classification_source: AiClassificationSource | str | None = None,
    ai_category_reviewed: bool = False,
    ai_category_overridden: bool = False,
    ai_predicted_priority: TicketPriority | str | None = None,
    ai_priority_confidence: float | None = None,
    ai_priority_classification_source: AiClassificationSource | str | None = None,
    ai_priority_reviewed: bool = False,
    ai_priority_overridden: bool = False,
    ai_sentiment_label: SentimentLabel | str | None = None,
    ai_sentiment_score: float | None = None,
    is_urgent_or_angry: bool = False,
    ai_sentiment_reviewed: bool = False,
    ai_sentiment_overridden: bool = False,
) -> Ticket:
    """Insert a new Ticket row with version=1 and flush to assign its identity."""
    timestamp_kwargs: dict[str, Any] = {}
    if created_at is not None:
        timestamp_kwargs["created_at"] = created_at
        timestamp_kwargs["updated_at"] = created_at

    ticket = Ticket(
        company_id=company_id,
        contact_id=contact_id,
        created_by_user_id=created_by_user_id,
        assigned_to_id=assigned_to_id,
        sla_policy_id=sla_policy_id,
        title=title,
        description=description,
        category=TicketCategory(category).value,
        priority=TicketPriority(priority).value,
        status=TicketStatus(status).value,
        version=1,
        sla_started_at=sla_started_at,
        first_response_target_minutes=first_response_target_minutes,
        resolution_target_minutes=resolution_target_minutes,
        first_response_due_at=first_response_due_at,
        resolution_due_at=resolution_due_at,
        sla_paused_at=sla_paused_at,
        waiting_paused_seconds=0,
        resolved_paused_seconds=0,
        ai_predicted_category=(
            TicketCategory(ai_predicted_category).value
            if ai_predicted_category is not None
            else None
        ),
        ai_category_confidence=ai_category_confidence,
        ai_classification_source=(
            AiClassificationSource(ai_classification_source).value
            if ai_classification_source is not None
            else None
        ),
        ai_category_reviewed=ai_category_reviewed,
        ai_category_overridden=ai_category_overridden,
        ai_predicted_priority=(
            TicketPriority(ai_predicted_priority).value
            if ai_predicted_priority is not None
            else None
        ),
        ai_priority_confidence=ai_priority_confidence,
        ai_priority_classification_source=(
            AiClassificationSource(ai_priority_classification_source).value
            if ai_priority_classification_source is not None
            else None
        ),
        ai_priority_reviewed=ai_priority_reviewed,
        ai_priority_overridden=ai_priority_overridden,
        ai_sentiment_label=(
            SentimentLabel(ai_sentiment_label).value
            if ai_sentiment_label is not None
            else None
        ),
        ai_sentiment_score=ai_sentiment_score,
        is_urgent_or_angry=is_urgent_or_angry,
        ai_sentiment_reviewed=ai_sentiment_reviewed,
        ai_sentiment_overridden=ai_sentiment_overridden,
        **timestamp_kwargs,
    )
    db.add(ticket)
    db.flush()
    return ticket


def get_by_id(
    db: Session,
    ticket_id: int,
    *,
    with_relations: bool = False,
    populate_existing: bool = False,
) -> Ticket | None:
    """Return a Ticket by primary key, optionally eager-loading related entities."""
    stmt = select(Ticket).where(Ticket.id == ticket_id)
    if with_relations:
        stmt = _apply_relation_loads(stmt)
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return db.scalar(stmt)


def get_by_id_for_update(
    db: Session,
    ticket_id: int,
    *,
    with_relations: bool = False,
    populate_existing: bool = False,
) -> Ticket | None:
    """Lock and return a Ticket row via FOR UPDATE with safe selectinload relations."""
    stmt = select(Ticket).where(Ticket.id == ticket_id).with_for_update()
    if with_relations:
        stmt = _apply_relation_loads(stmt)
    if populate_existing:
        stmt = stmt.execution_options(populate_existing=True)
    return db.scalar(stmt)


def list_filtered(
    db: Session,
    *,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
    unassigned_only: bool = False,
    contact_id: int | None = None,
    status: TicketStatus | str | None = None,
    priority: TicketPriority | str | None = None,
    category: TicketCategory | str | None = None,
    sla_breached: bool | None = None,
    is_urgent_or_angry: bool | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Ticket], int]:
    """Return paginated Tickets matching explicit service-supplied filters."""
    stmt = select(Ticket).options(
        selectinload(Ticket.company),
        selectinload(Ticket.contact),
        selectinload(Ticket.assigned_to_user),
    )
    if company_id is not None:
        stmt = stmt.where(Ticket.company_id == company_id)
    if assigned_to_id is not None:
        stmt = stmt.where(Ticket.assigned_to_id == assigned_to_id)
    if unassigned_only:
        stmt = stmt.where(Ticket.assigned_to_id.is_(None))
    if contact_id is not None:
        stmt = stmt.where(Ticket.contact_id == contact_id)
    if status is not None:
        stmt = stmt.where(Ticket.status == TicketStatus(status).value)
    if priority is not None:
        stmt = stmt.where(Ticket.priority == TicketPriority(priority).value)
    if category is not None:
        stmt = stmt.where(Ticket.category == TicketCategory(category).value)
    if sla_breached is True:
        stmt = stmt.where(
            or_(
                Ticket.first_response_breached_at.is_not(None),
                Ticket.resolution_breached_at.is_not(None),
            )
        )
    elif sla_breached is False:
        stmt = stmt.where(
            and_(
                Ticket.first_response_breached_at.is_(None),
                Ticket.resolution_breached_at.is_(None),
            )
        )
    if is_urgent_or_angry is not None:
        stmt = stmt.where(Ticket.is_urgent_or_angry.is_(is_urgent_or_angry))
    if search is not None and search.strip():
        pattern = escape_like_term(search.strip())
        stmt = stmt.where(
            or_(
                Ticket.title.ilike(pattern, escape="\\"),
                Ticket.description.ilike(pattern, escape="\\"),
            )
        )

    stmt = stmt.order_by(Ticket.created_at.desc(), Ticket.id.desc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


def update_with_version(
    db: Session,
    *,
    ticket_id: int,
    expected_version: int,
    values: dict[str, Any],
    updated_at: datetime,
) -> bool:
    """Atomically update permitted mutable columns iff Ticket.version matches expected_version."""
    if not values:
        raise ValueError("At least one mutable field must be provided for update_with_version.")

    disallowed = set(values.keys()) - _PERMITTED_VERSIONED_UPDATE_FIELDS
    if disallowed:
        raise ValueError(
            f"Disallowed field(s) in update_with_version: {sorted(disallowed)}"
        )

    normalized_values: dict[str, Any] = {}
    for key, val in values.items():
        if key == "category" and val is not None:
            normalized_values[key] = TicketCategory(val).value
        elif key == "priority" and val is not None:
            normalized_values[key] = TicketPriority(val).value
        elif key == "status" and val is not None:
            normalized_values[key] = TicketStatus(val).value
        elif key == "ai_predicted_category" and val is not None:
            normalized_values[key] = TicketCategory(val).value
        elif key == "ai_predicted_priority" and val is not None:
            normalized_values[key] = TicketPriority(val).value
        elif (
            key in {"ai_classification_source", "ai_priority_classification_source"}
            and val is not None
        ):
            normalized_values[key] = AiClassificationSource(val).value
        elif key == "ai_sentiment_label" and val is not None:
            normalized_values[key] = SentimentLabel(val).value
        else:
            normalized_values[key] = val

    stmt = (
        update(Ticket)
        .where(
            Ticket.id == ticket_id,
            Ticket.version == expected_version,
        )
        .values(
            **normalized_values,
            version=Ticket.version + 1,
            updated_at=updated_at,
        )
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    return int(result.rowcount or 0) == 1


def lock_overdue_sla_batch(
    db: Session,
    *,
    now: datetime,
    batch_size: int = 100,
) -> list[Ticket]:
    """Lock a bounded batch of unpaused overdue open tickets via FOR UPDATE SKIP LOCKED."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    stmt = (
        select(Ticket)
        .where(
            Ticket.status.not_in([TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value]),
            Ticket.sla_paused_at.is_(None),
            or_(
                and_(
                    Ticket.first_responded_at.is_(None),
                    Ticket.first_response_due_at < now,
                    or_(
                        Ticket.first_response_breached_at.is_(None),
                        Ticket.first_response_breach_notified_at.is_(None),
                    ),
                ),
                and_(
                    Ticket.resolved_at.is_(None),
                    Ticket.resolution_due_at < now,
                    or_(
                        Ticket.resolution_breached_at.is_(None),
                        Ticket.resolution_breach_notified_at.is_(None),
                    ),
                ),
            ),
        )
        .order_by(
            Ticket.first_response_due_at.asc(),
            Ticket.resolution_due_at.asc(),
            Ticket.id.asc(),
        )
        .limit(batch_size)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return list(db.scalars(stmt).all())


def update_sla_breach_metadata(
    db: Session,
    *,
    ticket_id: int,
    values: dict[str, Any],
) -> bool:
    """Persist SLA breach/escalation timestamps without incrementing Ticket.version."""
    if not values:
        raise ValueError("At least one breach metadata field must be provided.")

    disallowed = set(values.keys()) - _PERMITTED_BREACH_METADATA_FIELDS
    if disallowed:
        raise ValueError(
            f"Disallowed field(s) in update_sla_breach_metadata: {sorted(disallowed)}"
        )

    stmt = (
        update(Ticket)
        .where(Ticket.id == ticket_id)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    return int(result.rowcount or 0) == 1


def update_ai_sentiment_metadata(
    db: Session,
    *,
    ticket_id: int,
    values: dict[str, Any],
) -> bool:
    """Persist background customer-reply sentiment & urgency without bumping Ticket.version."""
    if not values:
        raise ValueError("At least one sentiment metadata field must be provided.")

    disallowed = set(values.keys()) - _PERMITTED_SENTIMENT_METADATA_FIELDS
    if disallowed:
        raise ValueError(
            f"Disallowed field(s) in update_ai_sentiment_metadata: {sorted(disallowed)}"
        )

    normalized_values: dict[str, Any] = {}
    for key, val in values.items():
        if key == "ai_sentiment_label" and val is not None:
            normalized_values[key] = SentimentLabel(val).value
        else:
            normalized_values[key] = val

    stmt = (
        update(Ticket)
        .where(Ticket.id == ticket_id)
        .values(**normalized_values)
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    return int(result.rowcount or 0) == 1


def lock_next_expired_resolved(
    db: Session,
    *,
    resolved_before: datetime,
) -> Ticket | None:
    """Lock the oldest expired Resolved ticket via FOR UPDATE SKIP LOCKED."""
    stmt = (
        select(Ticket)
        .where(
            Ticket.status == TicketStatus.RESOLVED.value,
            Ticket.resolved_at.is_not(None),
            Ticket.resolved_at < resolved_before,
        )
        .order_by(Ticket.resolved_at.asc(), Ticket.id.asc())
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return db.scalar(stmt)
