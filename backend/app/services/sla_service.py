"""SLA policy snapshot, deadline calculation, and pause/resume business logic."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError
from app.models.enums import TicketPriority
from app.models.ticket import Ticket
from app.repositories import sla_policy_repository, ticket_sla_pause_repository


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
