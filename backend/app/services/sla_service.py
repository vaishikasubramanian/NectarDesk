"""SLA policy snapshot, deadline calculation, and pause/resume business logic."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.models.enums import NotificationEventType, TicketPriority, TicketStatus, UserRole
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import (
    sla_policy_repository,
    ticket_repository,
    ticket_sla_pause_repository,
)
from app.schemas.sla import SlaPolicyResponse, SlaPolicyUpdateRequest
from app.services import notification_service

_SLA_VIEW_ROLES = frozenset(
    {
        UserRole.SUPPORT_AGENT.value,
        UserRole.TEAM_LEAD.value,
        UserRole.ADMIN.value,
    }
)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def build_initial_sla_fields(
    db: Session,
    *,
    priority: TicketPriority | str,
    now: datetime,
) -> dict[str, Any]:
    """Snapshot SLA policy targets and compute initial deadlines for a new ticket."""
    normalized_priority = TicketPriority(priority).value
    policy = sla_policy_repository.get_by_priority(db, normalized_priority)
    if policy is None:
        raise BusinessRuleError(
            f"SLA policy for priority '{normalized_priority}' is not configured.",
            code="SLA_POLICY_NOT_FOUND",
        )

    return {
        "sla_policy_id": policy.id,
        "sla_started_at": now,
        "first_response_target_minutes": policy.first_response_minutes,
        "resolution_target_minutes": policy.resolution_minutes,
        "first_response_due_at": now + timedelta(minutes=policy.first_response_minutes),
        "resolution_due_at": now + timedelta(minutes=policy.resolution_minutes),
    }


def recalculate_deadlines_for_priority(
    db: Session,
    ticket: Ticket,
    *,
    new_priority: TicketPriority | str,
) -> dict[str, Any]:
    """Recalculate open SLA deadlines from sla_started_at on a priority change.

    Preserves sla_started_at, completed first_responded_at / resolved_at deadlines,
    and accumulated pause counters. When called while sla_paused_at is active,
    uses only completed waiting_paused_seconds so resume_sla_in_tx later shifts
    by the full active pause delta exactly once without double-counting.
    """
    normalized_priority = TicketPriority(new_priority).value
    policy = sla_policy_repository.get_by_priority(db, normalized_priority)
    if policy is None:
        raise BusinessRuleError(
            f"SLA policy for priority '{normalized_priority}' is not configured.",
            code="SLA_POLICY_NOT_FOUND",
        )

    updates: dict[str, Any] = {
        "sla_policy_id": policy.id,
        "first_response_target_minutes": policy.first_response_minutes,
        "resolution_target_minutes": policy.resolution_minutes,
    }
    if ticket.first_responded_at is None:
        updates["first_response_due_at"] = (
            ticket.sla_started_at
            + timedelta(minutes=policy.first_response_minutes)
            + timedelta(seconds=ticket.waiting_paused_seconds)
        )
    if ticket.resolved_at is None:
        updates["resolution_due_at"] = (
            ticket.sla_started_at
            + timedelta(minutes=policy.resolution_minutes)
            + timedelta(
                seconds=ticket.waiting_paused_seconds + ticket.resolved_paused_seconds
            )
        )
    return updates


def pause_sla_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    paused_at: datetime,
    paused_by_user_id: int | None,
) -> dict[str, Any]:
    """Open a Waiting-on-Customer SLA pause interval and flush inside caller tx."""
    if ticket.sla_paused_at is not None:
        raise BusinessRuleError(
            "Ticket SLA is already paused.",
            code="SLA_ALREADY_PAUSED",
        )

    ticket_sla_pause_repository.create_pause(
        db,
        ticket_id=ticket.id,
        paused_at=paused_at,
        paused_by_user_id=paused_by_user_id,
        created_at=paused_at,
    )
    return {"sla_paused_at": paused_at}


def resume_sla_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    resumed_at: datetime,
    resumed_by_user_id: int | None,
) -> dict[str, Any]:
    """Close the active Waiting-on-Customer pause and shift open SLA deadlines forward."""
    if ticket.sla_paused_at is None:
        raise BusinessRuleError(
            "Ticket SLA is not currently paused.",
            code="SLA_NOT_PAUSED",
        )

    closed_pause = ticket_sla_pause_repository.close_active_pause(
        db,
        ticket_id=ticket.id,
        resumed_at=resumed_at,
        resumed_by_user_id=resumed_by_user_id,
    )
    if closed_pause is None:
        raise BusinessRuleError(
            "Active SLA pause record is missing for paused ticket.",
            code="SLA_PAUSE_MISSING",
        )

    paused_delta = resumed_at - closed_pause.paused_at
    paused_seconds = int(paused_delta.total_seconds())
    updates: dict[str, Any] = {
        "sla_paused_at": None,
        "waiting_paused_seconds": ticket.waiting_paused_seconds + paused_seconds,
    }
    if ticket.first_responded_at is None:
        updates["first_response_due_at"] = ticket.first_response_due_at + paused_delta
    if ticket.resolved_at is None:
        updates["resolution_due_at"] = ticket.resolution_due_at + paused_delta
    return updates


def apply_reopen_sla_adjustment(
    ticket: Ticket,
    *,
    reopened_at: datetime,
) -> dict[str, Any]:
    """Accumulate Resolved dwell time and shift resolution_due_at without altering FR SLA."""
    if ticket.resolved_at is None:
        raise BusinessRuleError(
            "Only Resolved tickets can be reopened.",
            code="INVALID_TICKET_STATUS",
        )
    if reopened_at < ticket.resolved_at:
        raise ValueError("Reopen timestamp cannot precede resolved_at.")

    resolved_delta = reopened_at - ticket.resolved_at
    return {
        "resolved_paused_seconds": (
            ticket.resolved_paused_seconds + int(resolved_delta.total_seconds())
        ),
        "resolution_due_at": ticket.resolution_due_at + resolved_delta,
        "resolved_at": None,
    }


def list_sla_policies(
    db: Session,
    *,
    acting_user: User,
) -> list[SlaPolicyResponse]:
    """List configured priority SLA policies for internal staff roles."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot view SLA policies.",
            code="INACTIVE_USER",
        )
    if acting_user.role not in _SLA_VIEW_ROLES:
        raise ForbiddenError(
            "Only internal support staff can view SLA policies.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    policies = sla_policy_repository.list_all(db)
    return [SlaPolicyResponse.model_validate(policy) for policy in policies]


def update_sla_policy(
    db: Session,
    priority: TicketPriority | str,
    payload: SlaPolicyUpdateRequest,
    *,
    acting_user: User,
) -> SlaPolicyResponse:
    """Update priority SLA targets (Admin-only) without altering existing ticket snapshots."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot update SLA policies.",
            code="INACTIVE_USER",
        )
    if acting_user.role != UserRole.ADMIN.value:
        raise ForbiddenError(
            "Only Administrators can update SLA policies.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        normalized_priority = TicketPriority(priority).value
    except ValueError as exc:
        raise BusinessRuleError(
            f"Unsupported SLA priority '{priority}'.",
            code="INVALID_SLA_PRIORITY",
        ) from exc

    try:
        policy = sla_policy_repository.get_by_priority_for_update(
            db, normalized_priority
        )
        if policy is None:
            db.rollback()
            raise NotFoundError(
                f"SLA policy for priority '{normalized_priority}' not found.",
                code="SLA_POLICY_NOT_FOUND",
            )

        next_first_response = (
            payload.first_response_minutes
            if payload.first_response_minutes is not None
            else policy.first_response_minutes
        )
        next_resolution = (
            payload.resolution_minutes
            if payload.resolution_minutes is not None
            else policy.resolution_minutes
        )
        if next_first_response < 1:
            db.rollback()
            raise BusinessRuleError(
                "First-response target minutes must be at least 1.",
                code="INVALID_SLA_TARGETS",
            )
        if next_resolution < next_first_response:
            db.rollback()
            raise BusinessRuleError(
                "Resolution target minutes must be greater than or equal to first-response target minutes.",
                code="INVALID_SLA_TARGETS",
            )

        now = utc_now()
        sla_policy_repository.update_targets(
            db,
            policy,
            first_response_minutes=next_first_response,
            resolution_minutes=next_resolution,
            updated_by_user_id=acting_user.id,
            updated_at=now,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    reloaded = sla_policy_repository.get_by_priority(
        db,
        normalized_priority,
        populate_existing=True,
    )
    if reloaded is None:
        raise NotFoundError(
            f"SLA policy for priority '{normalized_priority}' not found.",
            code="SLA_POLICY_NOT_FOUND",
        )
    return SlaPolicyResponse.model_validate(reloaded)


@dataclass(frozen=True)
class SlaBreachSweepResult:
    """Summary counts for a bounded SLA breach & escalation batch sweep."""

    scanned_count: int
    first_response_breaches: int
    resolution_breaches: int
    notifications_created: int


def evaluate_and_record_breaches_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    now: datetime,
) -> tuple[bool, bool, int]:
    """Detect overdue unpaused SLA milestones and persist metadata + alerts without bumping version.

    Returns (fr_newly_breached, res_newly_breached, notifications_created).
    """
    if (
        ticket.status in {TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value}
        or ticket.sla_paused_at is not None
    ):
        return False, False, 0

    fr_overdue = (
        ticket.first_responded_at is None
        and now > ticket.first_response_due_at
    )
    res_overdue = (
        ticket.resolved_at is None
        and now > ticket.resolution_due_at
    )

    fr_newly_breached = fr_overdue and ticket.first_response_breached_at is None
    res_newly_breached = res_overdue and ticket.resolution_breached_at is None
    needs_fr_notify = fr_overdue and ticket.first_response_breach_notified_at is None
    needs_res_notify = res_overdue and ticket.resolution_breach_notified_at is None

    if not (
        fr_newly_breached
        or res_newly_breached
        or needs_fr_notify
        or needs_res_notify
    ):
        return False, False, 0

    updates: dict[str, Any] = {}
    if fr_newly_breached:
        updates["first_response_breached_at"] = now
    if res_newly_breached:
        updates["resolution_breached_at"] = now
    if (fr_newly_breached or res_newly_breached) and ticket.escalated_at is None:
        updates["escalated_at"] = now

    notifications_created = 0
    if needs_fr_notify:
        fr_notified = notification_service.notify_sla_breach_in_tx(
            db,
            ticket,
            event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
            now=now,
        )
        notifications_created += len(fr_notified)
        updates["first_response_breach_notified_at"] = now

    if needs_res_notify:
        res_notified = notification_service.notify_sla_breach_in_tx(
            db,
            ticket,
            event_type=NotificationEventType.SLA_RESOLUTION_BREACH,
            now=now,
        )
        notifications_created += len(res_notified)
        updates["resolution_breach_notified_at"] = now

    if updates:
        ticket_repository.update_sla_breach_metadata(
            db,
            ticket_id=ticket.id,
            values=updates,
        )

    return fr_newly_breached, res_newly_breached, notifications_created


def sweep_overdue_sla_breaches(
    db: Session,
    *,
    now: datetime | None = None,
    batch_size: int = 100,
) -> SlaBreachSweepResult:
    """Lock a bounded batch of overdue open tickets (SKIP LOCKED), flag breaches, and notify once."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    effective_now = now or utc_now()
    fr_breaches = 0
    res_breaches = 0
    notifications_created = 0

    try:
        tickets = ticket_repository.lock_overdue_sla_batch(
            db,
            now=effective_now,
            batch_size=batch_size,
        )
        for ticket in tickets:
            fr_new, res_new, notif_count = evaluate_and_record_breaches_in_tx(
                db,
                ticket,
                now=effective_now,
            )
            if fr_new:
                fr_breaches += 1
            if res_new:
                res_breaches += 1
            notifications_created += notif_count

        db.commit()
    except Exception:
        db.rollback()
        raise

    return SlaBreachSweepResult(
        scanned_count=len(tickets),
        first_response_breaches=fr_breaches,
        resolution_breaches=res_breaches,
        notifications_created=notifications_created,
    )
