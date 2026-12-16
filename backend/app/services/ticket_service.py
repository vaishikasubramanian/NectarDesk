"""Core business services for ticket lifecycle, isolation, concurrency, and 7-day auto-close."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.models.enums import (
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
    ticket_repository,
    ticket_status_history_repository,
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
