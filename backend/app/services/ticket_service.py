"""Core business services for ticket lifecycle, isolation, concurrency, and 7-day auto-close."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import math
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.ai.category_classifier import combine_ticket_text
from app.ai.reply_suggester import (
    HistoricalResolutionCandidate,
    generate_fallback_reply_draft,
)
from app.ai.service import (
    get_category_ai_service,
    get_priority_ai_service,
    get_reply_ai_service,
    get_sentiment_ai_service,
)
from app.core.config import get_settings
from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.models.enums import (
    AiClassificationSource,
    SentimentLabel,
    StatusChangeSource,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import (
    company_repository,
    contact_repository,
    ticket_comment_repository,
    ticket_repository,
    ticket_status_history_repository,
)
from app.schemas.ai import (
    AiCategorizeRequest,
    AiCategorySuggestionResponse,
    AiPriorityRequest,
    AiPrioritySuggestionResponse,
    AiReplySuggestionResponse,
    AiSentimentRefreshRequest,
    AiSentimentResponse,
    AiSentimentReviewRequest,
    AiSimilarResolutionReference,
)
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.ticket import (
    CustomerTicketCreateRequest,
    TicketCreateRequest,
    TicketCustomerDetailResponse,
    TicketReopenRequest,
    TicketStaffDetailResponse,
    TicketStaffSummaryResponse,
    TicketStatusTransitionRequest,
    TicketSummaryResponse,
    TicketUpdateRequest,
)
from app.services import assignment_service, notification_service, sla_service

logger = logging.getLogger(__name__)

REOPEN_WINDOW = timedelta(days=7)

_STAFF_ROLES = frozenset(
    {
        UserRole.SUPPORT_AGENT.value,
        UserRole.TEAM_LEAD.value,
        UserRole.ADMIN.value,
    }
)
_CREATOR_STAFF_ROLES = frozenset({UserRole.TEAM_LEAD.value, UserRole.ADMIN.value})

_ALLOWED_STAFF_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.NEW: frozenset(),
    TicketStatus.OPEN: frozenset(
        {
            TicketStatus.IN_PROGRESS,
            TicketStatus.WAITING_ON_CUSTOMER,
            TicketStatus.RESOLVED,
        }
    ),
    TicketStatus.IN_PROGRESS: frozenset(
        {
            TicketStatus.OPEN,
            TicketStatus.WAITING_ON_CUSTOMER,
            TicketStatus.RESOLVED,
        }
    ),
    TicketStatus.WAITING_ON_CUSTOMER: frozenset(
        {
            TicketStatus.IN_PROGRESS,
            TicketStatus.RESOLVED,
        }
    ),
    TicketStatus.RESOLVED: frozenset({TicketStatus.CLOSED}),
    TicketStatus.CLOSED: frozenset(),
}


def _require_active_user(acting_user: User) -> None:
    """Reject inactive users as service-layer defense-in-depth."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot access tickets.",
            code="INACTIVE_USER",
        )


def assert_ticket_access(db: Session, ticket: Ticket, acting_user: User) -> None:
    """Enforce company-level Customer isolation and Support Agent assignment scope."""
    _require_active_user(acting_user)

    if acting_user.role == UserRole.CUSTOMER.value:
        if acting_user.company_id is None or ticket.company_id != acting_user.company_id:
            raise ForbiddenError(
                "You do not have permission to access this ticket.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        company = ticket.company or company_repository.get_by_id(
            db, acting_user.company_id
        )
        if company is None or not company.is_active:
            raise ForbiddenError(
                "Your company account is inactive.",
                code="INACTIVE_COMPANY",
            )
        return

    if acting_user.role == UserRole.SUPPORT_AGENT.value:
        if ticket.assigned_to_id != acting_user.id:
            raise ForbiddenError(
                "Support Agents can only access tickets assigned to them.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        return

    if acting_user.role in _CREATOR_STAFF_ROLES:
        return

    raise ForbiddenError(
        "You do not have permission to access this ticket.",
        code="INSUFFICIENT_PERMISSIONS",
    )


def auto_close_if_expired(
    db: Session,
    ticket: Ticket,
    *,
    now: datetime,
) -> bool:
    """Persist 7-day auto-closure on an expired Resolved ticket.

    Documented transaction exception: commits the Resolved -> Closed transition
    independently so expired closures survive subsequent 422 rejections (e.g.,
    REOPEN_WINDOW_EXPIRED or TICKET_CLOSED). Must run on a FOR UPDATE-locked
    ticket before any other writes; raises RuntimeError if unrelated pending
    session changes exist.
    """
    if ticket.status != TicketStatus.RESOLVED.value or ticket.resolved_at is None:
        return False
    if now <= ticket.resolved_at + REOPEN_WINDOW:
        return False

    unrelated_dirty = any(obj is not ticket for obj in db.dirty)
    if (
        db.new
        or db.deleted
        or unrelated_dirty
        or db.is_modified(ticket, include_collections=False)
    ):
        raise RuntimeError(
            "auto_close_if_expired must run in a clean transaction before other writes."
        )

    updated = ticket_repository.update_with_version(
        db,
        ticket_id=ticket.id,
        expected_version=ticket.version,
        values={
            "status": TicketStatus.CLOSED.value,
            "closed_at": now,
        },
        updated_at=now,
    )
    if not updated:
        db.rollback()
        raise ConflictError(
            "Ticket was modified concurrently during auto-closure.",
            code="STALE_VERSION",
        )

    ticket_status_history_repository.create(
        db,
        ticket_id=ticket.id,
        from_status=TicketStatus.RESOLVED,
        to_status=TicketStatus.CLOSED,
        changed_by_user_id=None,
        change_source=StatusChangeSource.SYSTEM_AUTO_CLOSE,
        note="Auto-closed after 7-day reopen window",
        created_at=now,
    )
    db.commit()
    db.refresh(ticket)
    return True


def _predict_category_safely(
    title: str,
    description: str,
) -> tuple[str | None, float | None, str | None, bool]:
    """Run local category prediction safely without ever blocking callers or returning partial data."""
    try:
        prediction = get_category_ai_service().predict_category(title, description)
        category_value = TicketCategory(prediction.predicted_category).value
        source_value = AiClassificationSource(prediction.source).value
        confidence = float(prediction.confidence)
        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("Predicted AI confidence outside [0.0, 1.0].")
        return (
            category_value,
            round(confidence, 4),
            source_value,
            bool(prediction.is_low_confidence),
        )
    except Exception as exc:
        logger.warning(
            "AI category prediction skipped safely (%s)",
            type(exc).__name__,
        )
        return None, None, None, True


def _is_stored_prediction_low_confidence(ticket: Ticket) -> bool:
    """Derive low-confidence indicator consistently for persisted ticket AI metadata."""
    if ticket.ai_predicted_category is None or ticket.ai_category_confidence is None:
        return True
    if ticket.ai_classification_source == AiClassificationSource.FALLBACK_RULES.value:
        return ticket.ai_category_confidence < 0.50
    min_confidence = get_settings().AI_CATEGORY_MIN_CONFIDENCE
    return ticket.ai_category_confidence < min_confidence


def _build_ai_category_response(
    ticket: Ticket,
    *,
    predicted_category: str | None,
    confidence: float | None,
    source: str | None,
    is_low_confidence: bool,
    persisted: bool,
) -> AiCategorySuggestionResponse:
    """Serialize a staff-only AI category suggestion DTO."""
    return AiCategorySuggestionResponse(
        ticket_id=ticket.id,
        version=ticket.version,
        current_category=TicketCategory(ticket.category),
        predicted_category=(
            TicketCategory(predicted_category) if predicted_category is not None else None
        ),
        confidence=confidence,
        source=AiClassificationSource(source) if source is not None else None,
        is_low_confidence=is_low_confidence,
        persisted=persisted,
        ai_category_reviewed=bool(ticket.ai_category_reviewed),
        ai_category_overridden=bool(ticket.ai_category_overridden),
    )


def _predict_priority_safely(
    title: str,
    description: str,
) -> tuple[str | None, float | None, str | None, bool]:
    """Run local priority prediction safely without blocking callers or returning partial data."""
    try:
        prediction = get_priority_ai_service().predict_priority(title, description)
        priority_value = TicketPriority(prediction.predicted_priority).value
        source_value = AiClassificationSource(prediction.source).value
        confidence = float(prediction.confidence)
        if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("Predicted AI priority confidence outside [0.0, 1.0].")
        return (
            priority_value,
            round(confidence, 4),
            source_value,
            bool(prediction.is_low_confidence),
        )
    except Exception as exc:
        logger.warning(
            "AI priority prediction skipped safely (%s)",
            type(exc).__name__,
        )
        return None, None, None, True


def _is_stored_priority_low_confidence(ticket: Ticket) -> bool:
    """Derive low-confidence indicator consistently for persisted ticket priority metadata."""
    if ticket.ai_predicted_priority is None or ticket.ai_priority_confidence is None:
        return True
    if ticket.ai_priority_classification_source == AiClassificationSource.FALLBACK_RULES.value:
        return ticket.ai_priority_confidence < 0.50
    min_confidence = get_settings().AI_PRIORITY_MIN_CONFIDENCE
    return ticket.ai_priority_confidence < min_confidence


def _build_ai_priority_response(
    ticket: Ticket,
    *,
    predicted_priority: str | None,
    confidence: float | None,
    source: str | None,
    is_low_confidence: bool,
    persisted: bool,
) -> AiPrioritySuggestionResponse:
    """Serialize a staff-only AI priority suggestion DTO."""
    return AiPrioritySuggestionResponse(
        ticket_id=ticket.id,
        version=ticket.version,
        current_priority=TicketPriority(ticket.priority),
        predicted_priority=(
            TicketPriority(predicted_priority) if predicted_priority is not None else None
        ),
        confidence=confidence,
        source=AiClassificationSource(source) if source is not None else None,
        is_low_confidence=is_low_confidence,
        persisted=persisted,
        ai_priority_reviewed=bool(ticket.ai_priority_reviewed),
        ai_priority_overridden=bool(ticket.ai_priority_overridden),
    )


def analyze_sentiment_safely(
    text: str,
) -> tuple[str | None, float | None, bool, str | None, bool]:
    """Run local sentiment & urgency analysis safely without failing callers or returning NaNs."""
    try:
        prediction = get_sentiment_ai_service().analyze_text(text)
        label_value = SentimentLabel(prediction.sentiment_label).value
        source_value = AiClassificationSource(prediction.source).value
        score = float(prediction.sentiment_score)
        if not math.isfinite(score) or not -1.0 <= score <= 1.0:
            raise ValueError("Predicted AI sentiment score outside [-1.0, 1.0].")
        return (
            label_value,
            round(score, 4),
            bool(prediction.is_urgent_or_angry),
            source_value,
            bool(prediction.is_low_confidence),
        )
    except Exception as exc:
        logger.warning(
            "AI sentiment analysis skipped safely (%s)",
            type(exc).__name__,
        )
        return None, None, False, None, True


def _resolve_sentiment_input(
    db: Session,
    ticket: Ticket,
) -> tuple[str, Literal["customer_comment", "ticket_body"], int | None]:
    """Select latest Customer public comment for sentiment analysis, falling back to ticket body."""
    latest_customer_comment = ticket_comment_repository.get_latest_customer_public_comment(
        db,
        ticket.id,
    )
    if latest_customer_comment is not None:
        return latest_customer_comment.body, "customer_comment", latest_customer_comment.id
    return combine_ticket_text(ticket.title, ticket.description), "ticket_body", None


def _is_stored_sentiment_low_confidence(ticket: Ticket) -> bool:
    """Derive low-confidence indicator consistently for persisted ticket sentiment."""
    if ticket.ai_sentiment_label is None or ticket.ai_sentiment_score is None:
        return True
    return abs(float(ticket.ai_sentiment_score)) < 0.25


def _build_ai_sentiment_response(
    ticket: Ticket,
    *,
    sentiment_label: str | None,
    sentiment_score: float | None,
    is_urgent_or_angry: bool,
    source: str | None,
    is_low_confidence: bool,
    persisted: bool,
    analyzed_source: Literal["customer_comment", "ticket_body"],
    analyzed_comment_id: int | None,
) -> AiSentimentResponse:
    """Serialize a staff-only AI sentiment & urgency DTO."""
    return AiSentimentResponse(
        ticket_id=ticket.id,
        version=ticket.version,
        sentiment_label=(
            SentimentLabel(sentiment_label) if sentiment_label is not None else None
        ),
        sentiment_score=sentiment_score,
        is_urgent_or_angry=bool(is_urgent_or_angry),
        source=AiClassificationSource(source) if source is not None else None,
        is_low_confidence=is_low_confidence,
        persisted=persisted,
        analyzed_source=analyzed_source,
        analyzed_comment_id=analyzed_comment_id,
        ai_sentiment_reviewed=bool(ticket.ai_sentiment_reviewed),
        ai_sentiment_overridden=bool(ticket.ai_sentiment_overridden),
    )


def _serialize_detail(
    ticket: Ticket,
    *,
    acting_user: User,
) -> TicketCustomerDetailResponse | TicketStaffDetailResponse:
    """Serialize a Ticket ORM instance using the caller's role-safe detail DTO."""
    if acting_user.role == UserRole.CUSTOMER.value:
        return TicketCustomerDetailResponse.model_validate(ticket)
    return TicketStaffDetailResponse.model_validate(ticket)


def create_ticket(
    db: Session,
    payload: CustomerTicketCreateRequest | TicketCreateRequest,
    *,
    acting_user: User,
) -> TicketCustomerDetailResponse | TicketStaffDetailResponse:
    """Create a ticket, initialize SLA targets, run round-robin, and emit notifications."""
    _require_active_user(acting_user)

    if acting_user.role == UserRole.SUPPORT_AGENT.value:
        raise ForbiddenError(
            "Support Agents are not permitted to create tickets.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    if acting_user.role == UserRole.CUSTOMER.value:
        if isinstance(payload, TicketCreateRequest) and (
            payload.company_id is not None or payload.contact_id is not None
        ):
            raise ForbiddenError(
                "Customers cannot specify company_id or contact_id.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        if acting_user.company_id is None:
            raise ForbiddenError(
                "Customer account is not associated with a company.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        company = company_repository.get_by_id(db, acting_user.company_id)
        if company is None or not company.is_active:
            raise ForbiddenError(
                "Your company account is inactive.",
                code="INACTIVE_COMPANY",
            )
        contact = contact_repository.get_by_user_id(db, acting_user.id)
        if contact is None or contact.company_id != company.id:
            raise BusinessRuleError(
                "Customer account does not have a valid linked CRM contact.",
                code="CONTACT_NOT_LINKED",
            )
        if not contact.is_active:
            raise ForbiddenError(
                "Your CRM contact record is inactive.",
                code="INACTIVE_CONTACT",
            )
    elif acting_user.role in _CREATOR_STAFF_ROLES:
        if not isinstance(payload, TicketCreateRequest) or payload.contact_id is None:
            raise BusinessRuleError(
                "contact_id is required when staff creates a ticket.",
                code="CONTACT_REQUIRED",
            )
        contact = contact_repository.get_by_id(db, payload.contact_id)
        if contact is None:
            raise NotFoundError("Contact not found.")

        if payload.company_id is not None and contact.company_id != payload.company_id:
            raise BusinessRuleError(
                "Selected contact does not belong to the specified company.",
                code="COMPANY_CONTACT_MISMATCH",
            )
        target_company_id = (
            payload.company_id if payload.company_id is not None else contact.company_id
        )
        company = company_repository.get_by_id(db, target_company_id)
        if company is None:
            raise NotFoundError("Company not found.")
        if not company.is_active:
            raise BusinessRuleError(
                "Cannot create a ticket for an inactive company.",
                code="INACTIVE_COMPANY",
            )
        if not contact.is_active:
            raise BusinessRuleError(
                "Cannot create a ticket for an inactive contact.",
                code="INACTIVE_CONTACT",
            )
    else:
        raise ForbiddenError(
            "You do not have permission to create tickets.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    # Run local AI predictions outside write transaction / row locks so AI failures
    # never block or roll back ticket creation and never overwrite user-selected fields.
    ai_category, ai_confidence, ai_source, _ = _predict_category_safely(
        payload.title,
        payload.description,
    )
    ai_priority, ai_priority_confidence, ai_priority_source, _ = _predict_priority_safely(
        payload.title,
        payload.description,
    )
    ai_sentiment_label, ai_sentiment_score, is_urgent_or_angry, _, _ = (
        analyze_sentiment_safely(combine_ticket_text(payload.title, payload.description))
    )

    try:
        now = sla_service.utc_now()
        sla_fields = sla_service.build_initial_sla_fields(
            db,
            priority=payload.priority,
            now=now,
        )
        ticket = ticket_repository.create(
            db,
            company_id=company.id,
            contact_id=contact.id,
            created_by_user_id=acting_user.id,
            assigned_to_id=None,
            title=payload.title,
            description=payload.description,
            category=payload.category,
            priority=payload.priority,
            status=TicketStatus.NEW,
            created_at=now,
            ai_predicted_category=ai_category,
            ai_category_confidence=ai_confidence,
            ai_classification_source=ai_source,
            ai_category_reviewed=False,
            ai_category_overridden=False,
            ai_predicted_priority=ai_priority,
            ai_priority_confidence=ai_priority_confidence,
            ai_priority_classification_source=ai_priority_source,
            ai_priority_reviewed=False,
            ai_priority_overridden=False,
            ai_sentiment_label=ai_sentiment_label,
            ai_sentiment_score=ai_sentiment_score,
            is_urgent_or_angry=is_urgent_or_angry,
            ai_sentiment_reviewed=False,
            ai_sentiment_overridden=False,
            **sla_fields,
        )
        ticket_status_history_repository.create(
            db,
            ticket_id=ticket.id,
            from_status=None,
            to_status=TicketStatus.NEW,
            changed_by_user_id=acting_user.id,
            change_source=StatusChangeSource.USER,
            note="Ticket created",
            created_at=now,
        )
        assignment_service.assign_ticket_round_robin_in_tx(
            db,
            ticket,
            now=now,
            transition_new_to_open=True,
        )
        notification_service.notify_new_ticket_in_tx(db, ticket, now=now)
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(
        db,
        ticket.id,
        with_relations=True,
        populate_existing=True,
    )
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _serialize_detail(reloaded, acting_user=acting_user)


def list_tickets(
    db: Session,
    *,
    acting_user: User,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
    unassigned_only: bool = False,
    contact_id: int | None = None,
    status: TicketStatus | None = None,
    priority: TicketPriority | None = None,
    category: TicketCategory | None = None,
    sla_breached: bool | None = None,
    is_urgent_or_angry: bool | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[TicketSummaryResponse] | PaginatedResponse[TicketStaffSummaryResponse]:
    """List paginated tickets strictly scoped by the authenticated user's role."""
    _require_active_user(acting_user)
    pagination = PaginationParams(limit=limit, offset=offset)

    scoped_company_id = company_id
    scoped_assigned_to_id = assigned_to_id

    if acting_user.role == UserRole.CUSTOMER.value:
        if acting_user.company_id is None:
            raise ForbiddenError(
                "Customer account is not associated with a company.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        company = company_repository.get_by_id(db, acting_user.company_id)
        if company is None or not company.is_active:
            raise ForbiddenError(
                "Your company account is inactive.",
                code="INACTIVE_COMPANY",
            )
        if (
            (company_id is not None and company_id != acting_user.company_id)
            or assigned_to_id is not None
            or unassigned_only
            or sla_breached is not None
            or is_urgent_or_angry is not None
        ):
            raise ForbiddenError(
                "Customers cannot filter across companies or by internal ticket attributes.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        scoped_company_id = acting_user.company_id
    elif acting_user.role == UserRole.SUPPORT_AGENT.value:
        if (
            (assigned_to_id is not None and assigned_to_id != acting_user.id)
            or unassigned_only
        ):
            raise ForbiddenError(
                "Support Agents can only list tickets assigned to themselves.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        scoped_assigned_to_id = acting_user.id
    elif acting_user.role not in _CREATOR_STAFF_ROLES:
        raise ForbiddenError(
            "You do not have permission to list tickets.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    items, total = ticket_repository.list_filtered(
        db,
        company_id=scoped_company_id,
        assigned_to_id=scoped_assigned_to_id,
        unassigned_only=unassigned_only,
        contact_id=contact_id,
        status=status,
        priority=priority,
        category=category,
        sla_breached=sla_breached,
        is_urgent_or_angry=is_urgent_or_angry,
        search=search,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    if acting_user.role == UserRole.CUSTOMER.value:
        return PaginatedResponse[TicketSummaryResponse](
            items=[TicketSummaryResponse.model_validate(item) for item in items],
            total=total,
            limit=pagination.limit,
            offset=pagination.offset,
        )
    return PaginatedResponse[TicketStaffSummaryResponse](
        items=[TicketStaffSummaryResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def list_contact_ticket_history(
    db: Session,
    contact_id: int,
    *,
    acting_user: User,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[TicketStaffSummaryResponse]:
    """Return paginated ticket summaries for a CRM Contact (staff roles only)."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can view contact ticket history.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    contact = contact_repository.get_by_id(db, contact_id)
    if contact is None:
        raise NotFoundError("Contact not found.")

    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = ticket_repository.list_filtered(
        db,
        contact_id=contact.id,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[TicketStaffSummaryResponse](
        items=[TicketStaffSummaryResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_ticket_detail(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
) -> TicketCustomerDetailResponse | TicketStaffDetailResponse:
    """Retrieve a single ticket with access enforcement and lazy 7-day auto-close."""
    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=True)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    assert_ticket_access(db, ticket, acting_user)

    now = sla_service.utc_now()
    if (
        ticket.status == TicketStatus.RESOLVED.value
        and ticket.resolved_at is not None
        and now > ticket.resolved_at + REOPEN_WINDOW
    ):
        locked = ticket_repository.get_by_id_for_update(
            db,
            ticket_id,
            populate_existing=True,
        )
        if locked is not None and auto_close_if_expired(db, locked, now=now):
            reloaded = ticket_repository.get_by_id(
                db,
                ticket_id,
                with_relations=True,
                populate_existing=True,
            )
            if reloaded is None:
                raise NotFoundError("Ticket not found.")
            ticket = reloaded

    return _serialize_detail(ticket, acting_user=acting_user)


def update_ticket(
    db: Session,
    ticket_id: int,
    payload: TicketUpdateRequest,
    *,
    acting_user: User,
) -> TicketStaffDetailResponse:
    """Update editable ticket fields with optimistic concurrency and SLA recalculation."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can update ticket attributes.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets cannot be modified.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        mutable_fields = payload.model_fields_set - {"version"}
        values: dict[str, Any] = {}
        if "title" in mutable_fields and payload.title is not None:
            values["title"] = payload.title
        if "description" in mutable_fields and payload.description is not None:
            values["description"] = payload.description
        if "category" in mutable_fields and payload.category is not None:
            new_category = payload.category.value
            values["category"] = new_category
            values["ai_category_reviewed"] = True
            values["ai_category_overridden"] = (
                ticket.ai_predicted_category is not None
                and new_category != ticket.ai_predicted_category
            )
        if "priority" in mutable_fields and payload.priority is not None:
            new_priority = payload.priority.value
            values["priority"] = new_priority
            values["ai_priority_reviewed"] = True
            values["ai_priority_overridden"] = (
                ticket.ai_predicted_priority is not None
                and new_priority != ticket.ai_predicted_priority
            )
            if new_priority != ticket.priority:
                values.update(
                    sla_service.recalculate_deadlines_for_priority(
                        db,
                        ticket,
                        new_priority=new_priority,
                    )
                )

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(
        db,
        ticket_id,
        with_relations=True,
        populate_existing=True,
    )
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return TicketStaffDetailResponse.model_validate(reloaded)


def transition_ticket_status(
    db: Session,
    ticket_id: int,
    payload: TicketStatusTransitionRequest,
    *,
    acting_user: User,
) -> TicketStaffDetailResponse:
    """Transition ticket status per workflow rules, managing SLA pauses and history."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can transition ticket status.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        current_status = TicketStatus(ticket.status)
        if current_status == TicketStatus.CLOSED:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets are terminal and cannot change status.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        target_status = payload.status

        if (
            current_status == TicketStatus.NEW
            and target_status == TicketStatus.OPEN
            and ticket.assigned_to_id is None
        ):
            db.rollback()
            raise BusinessRuleError(
                "Unassigned New tickets must be assigned before moving to Open.",
                code="ASSIGNMENT_REQUIRED",
            )

        allowed_targets = _ALLOWED_STAFF_TRANSITIONS.get(current_status, frozenset())
        if target_status not in allowed_targets:
            db.rollback()
            raise BusinessRuleError(
                f"Cannot transition ticket from '{current_status.value}' to '{target_status.value}'.",
                code="INVALID_STATUS_TRANSITION",
            )

        values: dict[str, Any] = {"status": target_status.value}
        if current_status == TicketStatus.WAITING_ON_CUSTOMER:
            values.update(
                sla_service.resume_sla_in_tx(
                    db,
                    ticket,
                    resumed_at=now,
                    resumed_by_user_id=acting_user.id,
                )
            )
        if target_status == TicketStatus.WAITING_ON_CUSTOMER:
            values.update(
                sla_service.pause_sla_in_tx(
                    db,
                    ticket,
                    paused_at=now,
                    paused_by_user_id=acting_user.id,
                )
            )
        if target_status == TicketStatus.RESOLVED:
            values["resolved_at"] = now
            values["closed_at"] = None
        elif target_status == TicketStatus.CLOSED:
            values["closed_at"] = now

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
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
            from_status=current_status,
            to_status=target_status,
            changed_by_user_id=acting_user.id,
            change_source=StatusChangeSource.USER,
            note=payload.note,
            created_at=now,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(
        db,
        ticket_id,
        with_relations=True,
        populate_existing=True,
    )
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return TicketStaffDetailResponse.model_validate(reloaded)


def reopen_ticket(
    db: Session,
    ticket_id: int,
    payload: TicketReopenRequest,
    *,
    acting_user: User,
) -> TicketCustomerDetailResponse | TicketStaffDetailResponse:
    """Reopen a Resolved ticket within 7 days, preserving SLA & assigning if unassigned."""
    _require_active_user(acting_user)

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        if auto_close_if_expired(db, ticket, now=now):
            raise BusinessRuleError(
                "The 7-day reopen window has expired and the ticket is now Closed.",
                code="REOPEN_WINDOW_EXPIRED",
            )

        if ticket.status != TicketStatus.RESOLVED.value:
            db.rollback()
            raise BusinessRuleError(
                "Only Resolved tickets can be reopened.",
                code="INVALID_TICKET_STATUS",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        sla_updates = sla_service.apply_reopen_sla_adjustment(ticket, reopened_at=now)
        values: dict[str, Any] = {
            "status": TicketStatus.OPEN.value,
            **sla_updates,
        }
        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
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
            from_status=TicketStatus.RESOLVED,
            to_status=TicketStatus.OPEN,
            changed_by_user_id=acting_user.id,
            change_source=StatusChangeSource.USER,
            note=payload.reason,
            created_at=now,
        )

        # Sync ORM state after synchronize_session=False update before round-robin
        synced_ticket = ticket_repository.get_by_id(
            db,
            ticket.id,
            populate_existing=True,
        )
        if synced_ticket is not None and synced_ticket.assigned_to_id is None:
            assignment_service.assign_ticket_round_robin_in_tx(
                db,
                synced_ticket,
                now=now,
                transition_new_to_open=False,
            )

        db.commit()
    except BusinessRuleError as exc:
        if exc.code != "REOPEN_WINDOW_EXPIRED":
            db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(
        db,
        ticket_id,
        with_relations=True,
        populate_existing=True,
    )
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _serialize_detail(reloaded, acting_user=acting_user)


def sweep_expired_resolved_tickets(
    db: Session,
    *,
    now: datetime | None = None,
    batch_size: int = 100,
) -> int:
    """Auto-close up to batch_size expired Resolved tickets using FOR UPDATE SKIP LOCKED."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    effective_now = now or sla_service.utc_now()
    resolved_before = effective_now - REOPEN_WINDOW
    closed_count = 0

    for _ in range(batch_size):
        try:
            ticket = ticket_repository.lock_next_expired_resolved(
                db,
                resolved_before=resolved_before,
            )
            if ticket is None:
                db.rollback()
                break
            if auto_close_if_expired(db, ticket, now=effective_now):
                closed_count += 1
        except Exception:
            db.rollback()
            raise

    return closed_count


def get_ticket_ai_category_suggestion(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
) -> AiCategorySuggestionResponse:
    """Return stored AI category suggestion or a read-only non-persisted live fallback."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can view AI ticket suggestions.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=False)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    assert_ticket_access(db, ticket, acting_user)

    if ticket.ai_predicted_category is not None:
        return _build_ai_category_response(
            ticket,
            predicted_category=ticket.ai_predicted_category,
            confidence=ticket.ai_category_confidence,
            source=ticket.ai_classification_source,
            is_low_confidence=_is_stored_prediction_low_confidence(ticket),
            persisted=True,
        )

    pred_cat, pred_conf, pred_source, is_low_conf = _predict_category_safely(
        ticket.title,
        ticket.description,
    )
    return _build_ai_category_response(
        ticket,
        predicted_category=pred_cat,
        confidence=pred_conf,
        source=pred_source,
        is_low_confidence=is_low_conf,
        persisted=False,
    )


def refresh_ticket_ai_category(
    db: Session,
    ticket_id: int,
    payload: AiCategorizeRequest,
    *,
    acting_user: User,
) -> AiCategorySuggestionResponse:
    """Re-run and persist AI category prediction without overwriting category or review flag."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can refresh AI ticket categorization.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    is_low_conf = True
    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets cannot be modified.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        pred_cat, pred_conf, pred_source, is_low_conf = _predict_category_safely(
            ticket.title,
            ticket.description,
        )
        values: dict[str, Any] = {
            "ai_predicted_category": pred_cat,
            "ai_category_confidence": pred_conf,
            "ai_classification_source": pred_source,
        }
        if ticket.ai_category_reviewed:
            values["ai_category_overridden"] = (
                pred_cat is not None and ticket.category != pred_cat
            )

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(db, ticket_id, populate_existing=True)
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _build_ai_category_response(
        reloaded,
        predicted_category=reloaded.ai_predicted_category,
        confidence=reloaded.ai_category_confidence,
        source=reloaded.ai_classification_source,
        is_low_confidence=is_low_conf,
        persisted=reloaded.ai_predicted_category is not None,
    )


def get_ticket_ai_priority_suggestion(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
) -> AiPrioritySuggestionResponse:
    """Return stored AI priority suggestion or a read-only non-persisted live fallback."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can view AI ticket suggestions.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=False)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    assert_ticket_access(db, ticket, acting_user)

    if ticket.ai_predicted_priority is not None:
        return _build_ai_priority_response(
            ticket,
            predicted_priority=ticket.ai_predicted_priority,
            confidence=ticket.ai_priority_confidence,
            source=ticket.ai_priority_classification_source,
            is_low_confidence=_is_stored_priority_low_confidence(ticket),
            persisted=True,
        )

    pred_prio, pred_conf, pred_source, is_low_conf = _predict_priority_safely(
        ticket.title,
        ticket.description,
    )
    return _build_ai_priority_response(
        ticket,
        predicted_priority=pred_prio,
        confidence=pred_conf,
        source=pred_source,
        is_low_confidence=is_low_conf,
        persisted=False,
    )


def refresh_ticket_ai_priority(
    db: Session,
    ticket_id: int,
    payload: AiPriorityRequest,
    *,
    acting_user: User,
) -> AiPrioritySuggestionResponse:
    """Re-run and persist AI priority prediction without altering ticket priority, SLA, or review."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can refresh AI ticket priority.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    is_low_conf = True
    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets cannot be modified.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        pred_prio, pred_conf, pred_source, is_low_conf = _predict_priority_safely(
            ticket.title,
            ticket.description,
        )
        values: dict[str, Any] = {
            "ai_predicted_priority": pred_prio,
            "ai_priority_confidence": pred_conf,
            "ai_priority_classification_source": pred_source,
        }
        if ticket.ai_priority_reviewed:
            values["ai_priority_overridden"] = (
                pred_prio is not None and ticket.priority != pred_prio
            )

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(db, ticket_id, populate_existing=True)
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _build_ai_priority_response(
        reloaded,
        predicted_priority=reloaded.ai_predicted_priority,
        confidence=reloaded.ai_priority_confidence,
        source=reloaded.ai_priority_classification_source,
        is_low_confidence=is_low_conf,
        persisted=reloaded.ai_predicted_priority is not None,
    )


def get_ticket_ai_sentiment(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
) -> AiSentimentResponse:
    """Return stored ticket sentiment & urgency or read-only live analysis without DB writes."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can view AI ticket sentiment.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=False)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    assert_ticket_access(db, ticket, acting_user)

    text_to_analyze, analyzed_source, analyzed_comment_id = _resolve_sentiment_input(
        db,
        ticket,
    )
    if ticket.ai_sentiment_label is not None or ticket.ai_sentiment_reviewed:
        return _build_ai_sentiment_response(
            ticket,
            sentiment_label=ticket.ai_sentiment_label,
            sentiment_score=ticket.ai_sentiment_score,
            is_urgent_or_angry=bool(ticket.is_urgent_or_angry),
            source=None,
            is_low_confidence=_is_stored_sentiment_low_confidence(ticket),
            persisted=True,
            analyzed_source=analyzed_source,
            analyzed_comment_id=analyzed_comment_id,
        )

    pred_label, pred_score, pred_urgent, pred_source, is_low_conf = analyze_sentiment_safely(
        text_to_analyze
    )
    return _build_ai_sentiment_response(
        ticket,
        sentiment_label=pred_label,
        sentiment_score=pred_score,
        is_urgent_or_angry=pred_urgent,
        source=pred_source,
        is_low_confidence=is_low_conf,
        persisted=False,
        analyzed_source=analyzed_source,
        analyzed_comment_id=analyzed_comment_id,
    )


def refresh_ticket_ai_sentiment(
    db: Session,
    ticket_id: int,
    payload: AiSentimentRefreshRequest,
    *,
    acting_user: User,
) -> AiSentimentResponse:
    """Re-run and persist sentiment & urgency from latest Customer reply or ticket body."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can refresh AI ticket sentiment.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    is_low_conf = True
    pred_source: str | None = None
    analyzed_source: Literal["customer_comment", "ticket_body"] = "ticket_body"
    analyzed_comment_id: int | None = None

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets cannot be modified.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        if ticket.ai_sentiment_reviewed:
            db.rollback()
            raise BusinessRuleError(
                "Ticket sentiment has already been reviewed by staff. "
                "Use the sentiment-review endpoint to update reviewed sentiment.",
                code="SENTIMENT_ALREADY_REVIEWED",
            )

        text_to_analyze, analyzed_source, analyzed_comment_id = _resolve_sentiment_input(
            db,
            ticket,
        )
        pred_label, pred_score, pred_urgent, pred_source, is_low_conf = (
            analyze_sentiment_safely(text_to_analyze)
        )
        values: dict[str, Any] = {
            "ai_sentiment_label": pred_label,
            "ai_sentiment_score": pred_score,
            "is_urgent_or_angry": pred_urgent,
        }

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(db, ticket_id, populate_existing=True)
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _build_ai_sentiment_response(
        reloaded,
        sentiment_label=reloaded.ai_sentiment_label,
        sentiment_score=reloaded.ai_sentiment_score,
        is_urgent_or_angry=bool(reloaded.is_urgent_or_angry),
        source=pred_source,
        is_low_confidence=is_low_conf,
        persisted=reloaded.ai_sentiment_label is not None,
        analyzed_source=analyzed_source,
        analyzed_comment_id=analyzed_comment_id,
    )


def review_ticket_ai_sentiment(
    db: Session,
    ticket_id: int,
    payload: AiSentimentReviewRequest,
    *,
    acting_user: User,
) -> AiSentimentResponse:
    """Confirm or override ticket sentiment & urgency and mark it reviewed with locking."""
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can review AI ticket sentiment.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    analyzed_source: Literal["customer_comment", "ticket_body"] = "ticket_body"
    analyzed_comment_id: int | None = None

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Closed tickets cannot be modified.",
                code="TICKET_CLOSED",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        if payload.sentiment_label is None and ticket.ai_sentiment_label is None:
            db.rollback()
            raise BusinessRuleError(
                "sentiment_label is required when no AI sentiment label exists yet.",
                code="SENTIMENT_NOT_AVAILABLE",
            )

        _, analyzed_source, analyzed_comment_id = _resolve_sentiment_input(db, ticket)

        new_label = (
            payload.sentiment_label.value
            if payload.sentiment_label is not None
            else ticket.ai_sentiment_label
        )
        new_urgent = (
            payload.is_urgent_or_angry
            if payload.is_urgent_or_angry is not None
            else bool(ticket.is_urgent_or_angry)
        )
        changed_from_current = (
            ticket.ai_sentiment_label is not None and new_label != ticket.ai_sentiment_label
        ) or (new_urgent != bool(ticket.is_urgent_or_angry))

        values: dict[str, Any] = {
            "ai_sentiment_label": new_label,
            "is_urgent_or_angry": new_urgent,
            "ai_sentiment_reviewed": True,
            "ai_sentiment_overridden": bool(ticket.ai_sentiment_overridden) or changed_from_current,
        }

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = ticket_repository.get_by_id(db, ticket_id, populate_existing=True)
    if reloaded is None:
        raise NotFoundError("Ticket not found.")
    return _build_ai_sentiment_response(
        reloaded,
        sentiment_label=reloaded.ai_sentiment_label,
        sentiment_score=reloaded.ai_sentiment_score,
        is_urgent_or_angry=bool(reloaded.is_urgent_or_angry),
        source=None,
        is_low_confidence=_is_stored_sentiment_low_confidence(reloaded),
        persisted=True,
        analyzed_source=analyzed_source,
        analyzed_comment_id=analyzed_comment_id,
    )


def get_ticket_ai_reply_suggestion(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
    include_latest_customer_comment: bool = True,
) -> AiReplySuggestionResponse:
    """Generate a non-persisted, editable draft reply grounded in same-company resolved tickets.

    Strictly read-only: creates no comments/notifications/history, never auto-sends,
    and never mutates Ticket status or version.
    """
    _require_active_user(acting_user)
    if acting_user.role not in _STAFF_ROLES:
        raise ForbiddenError(
            "Only internal support staff can request AI reply suggestions.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=True)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    assert_ticket_access(db, ticket, acting_user)

    recipient_name = ticket.contact.full_name if ticket.contact is not None else None
    latest_customer_comment_body: str | None = None
    if include_latest_customer_comment:
        latest_comment = ticket_comment_repository.get_latest_customer_public_comment(
            db,
            ticket.id,
        )
        if latest_comment is not None:
            latest_customer_comment_body = latest_comment.body

    max_candidates = get_settings().AI_REPLY_MAX_CANDIDATES
    raw_candidates = (
        ticket_comment_repository.list_same_company_resolved_public_staff_resolutions(
            db,
            company_id=ticket.company_id,
            exclude_ticket_id=ticket.id,
            limit=max_candidates,
        )
    )
    candidates = [
        HistoricalResolutionCandidate(
            ticket_id=row["ticket_id"],
            title=row["title"],
            description=row["description"],
            category=row["category"],
            status=row["status"],
            resolved_at=row["resolved_at"],
            public_resolution_reply=row["public_resolution_reply"],
        )
        for row in raw_candidates
    ]

    try:
        suggestion = get_reply_ai_service().suggest_reply(
            title=ticket.title,
            description=ticket.description,
            category=ticket.category,
            candidates=candidates,
            latest_customer_comment=latest_customer_comment_body,
            recipient_name=recipient_name,
            sentiment_label=ticket.ai_sentiment_label,
            is_urgent_or_angry=bool(ticket.is_urgent_or_angry),
        )
    except Exception as exc:
        logger.warning(
            "AI reply suggestion fell back safely (%s)",
            type(exc).__name__,
        )
        suggestion = generate_fallback_reply_draft(
            title=ticket.title,
            category=ticket.category,
            recipient_name=recipient_name,
            sentiment_label=ticket.ai_sentiment_label,
            is_urgent_or_angry=bool(ticket.is_urgent_or_angry),
            analyzed_query_source=(
                "ticket_body_and_customer_comment"
                if latest_customer_comment_body
                else "ticket_body"
            ),
            fallback_reason="service_error",
        )

    return AiReplySuggestionResponse(
        ticket_id=ticket.id,
        version=ticket.version,
        draft_body=suggestion.draft_body,
        source=suggestion.source,  # type: ignore[arg-type]
        is_draft_only=True,
        fallback_reason=suggestion.fallback_reason,
        analyzed_query_source=suggestion.analyzed_query_source,  # type: ignore[arg-type]
        similar_tickets=[
            AiSimilarResolutionReference(
                ticket_id=ref.ticket_id,
                title=ref.title,
                status=TicketStatus(ref.status),
                similarity_score=ref.similarity_score,
                resolved_at=ref.resolved_at,
                resolution_reply_excerpt=ref.resolution_reply_excerpt,
            )
            for ref in suggestion.similar_tickets
        ],
    )
