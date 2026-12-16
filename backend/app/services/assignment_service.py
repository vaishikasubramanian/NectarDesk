"""Ticket assignment services for transactional round-robin and manual assignment."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.models.enums import (
    AssignmentType,
    StatusChangeSource,
    TicketStatus,
    UserRole,
)
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import (
    round_robin_repository,
    ticket_assignment_repository,
    ticket_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas.ticket import TicketAssignRequest, TicketStaffDetailResponse
from app.services import notification_service

_MANUAL_ASSIGNERS = frozenset({UserRole.TEAM_LEAD.value, UserRole.ADMIN.value})


def assign_ticket_round_robin_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    now: datetime,
    transition_new_to_open: bool = True,
) -> int | None:
    """Assign an unassigned ticket to the next eligible Support Agent using FOR UPDATE.

    Flushes changes inside the caller's active transaction and never commits or rolls back.
    Leaves the ticket unassigned and round_robin_state untouched if no agent is eligible.
    """
    state = round_robin_repository.get_state_for_update(db)
    eligible_ids = user_repository.get_round_robin_eligible_agent_ids(db)
    if not eligible_ids:
        return None

    last_id = state.last_assigned_agent_id
    selected_id = next(
        (agent_id for agent_id in eligible_ids if last_id is None or agent_id > last_id),
        eligible_ids[0],
    )

    round_robin_repository.update_last_assigned(
        db,
        state,
        selected_id,
        updated_at=now,
    )
    ticket.assigned_to_id = selected_id
    ticket.updated_at = now

    if transition_new_to_open and ticket.status == TicketStatus.NEW.value:
        ticket.status = TicketStatus.OPEN.value
        ticket_status_history_repository.create(
            db,
            ticket_id=ticket.id,
            from_status=TicketStatus.NEW,
            to_status=TicketStatus.OPEN,
            changed_by_user_id=None,
            change_source=StatusChangeSource.SYSTEM_AUTO_ASSIGN,
            note="Automatically assigned via round-robin",
            created_at=now,
        )

    assignment = ticket_assignment_repository.create(
        db,
        ticket_id=ticket.id,
        assigned_to_id=selected_id,
        assigned_by_user_id=None,
        assignment_type=AssignmentType.ROUND_ROBIN,
        assigned_at=now,
    )
    db.flush()

    notification_service.notify_ticket_assigned_in_tx(
        db,
        ticket,
        assignee_id=selected_id,
        assignment_id=assignment.id,
        now=now,
    )
    return selected_id


def assign_ticket_manually(
    db: Session,
    ticket_id: int,
    payload: TicketAssignRequest,
    *,
    acting_user: User,
) -> TicketStaffDetailResponse:
    """Manually assign or reassign an active ticket to any active Support Agent."""
    if not acting_user.is_active or acting_user.role not in _MANUAL_ASSIGNERS:
        raise ForbiddenError(
            "Only active Team Leads or Admins can manually assign tickets.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        ticket = ticket_repository.get_by_id_for_update(db, ticket_id)
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        if ticket.status in {TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value}:
            db.rollback()
            raise BusinessRuleError(
                "Cannot assign or reassign a Resolved or Closed ticket.",
                code="INVALID_TICKET_STATUS",
            )

        if ticket.version != payload.version:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        if ticket.assigned_to_id == payload.assigned_to_id:
            db.rollback()
            raise BusinessRuleError(
                "Ticket is already assigned to this Support Agent.",
                code="ALREADY_ASSIGNED",
            )

        target_agent = user_repository.get_active_support_agent_for_update(
            db,
            payload.assigned_to_id,
        )
        if target_agent is None:
            existing_user = user_repository.get_by_id(db, payload.assigned_to_id)
            db.rollback()
            if existing_user is None:
                raise NotFoundError("Target Support Agent not found.")
            raise BusinessRuleError(
                "Target user must be an active Support Agent.",
                code="INVALID_ASSIGNEE",
            )

        now = datetime.now(UTC)
        ticket_assignment_repository.close_active_for_ticket(
            db,
            ticket.id,
            ended_at=now,
        )
        assignment = ticket_assignment_repository.create(
            db,
            ticket_id=ticket.id,
            assigned_to_id=target_agent.id,
            assigned_by_user_id=acting_user.id,
            assignment_type=AssignmentType.MANUAL,
            assigned_at=now,
        )

        update_values: dict[str, Any] = {"assigned_to_id": target_agent.id}
        if ticket.status == TicketStatus.NEW.value:
            update_values["status"] = TicketStatus.OPEN.value
            ticket_status_history_repository.create(
                db,
                ticket_id=ticket.id,
                from_status=TicketStatus.NEW,
                to_status=TicketStatus.OPEN,
                changed_by_user_id=acting_user.id,
                change_source=StatusChangeSource.USER,
                note="Assigned manually to Support Agent",
                created_at=now,
            )

        updated = ticket_repository.update_with_version(
            db,
            ticket_id=ticket.id,
            expected_version=payload.version,
            values=update_values,
            updated_at=now,
        )
        if not updated:
            db.rollback()
            raise ConflictError(
                "Ticket has been modified by another user. Reload and retry.",
                code="STALE_VERSION",
            )

        notification_service.notify_ticket_assigned_in_tx(
            db,
            ticket,
            assignee_id=target_agent.id,
            assignment_id=assignment.id,
            now=now,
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
