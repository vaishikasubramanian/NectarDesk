"""Checkpoint 1 tests for sla_service, assignment_service, and notification_service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError, NotFoundError
from app.core.security import hash_password
from app.models import (
    AssignmentType,
    Company,
    Notification,
    NotificationEventType,
    RoundRobinState,
    StatusChangeSource,
    Ticket,
    TicketAssignment,
    TicketCategory,
    TicketPriority,
    TicketSlaPause,
    TicketStatus,
    TicketStatusHistory,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    round_robin_repository,
    sla_policy_repository,
    ticket_assignment_repository,
    ticket_comment_repository,
    ticket_repository,
    ticket_sla_pause_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas.ticket import TicketAssignRequest
from app.services import assignment_service, notification_service, sla_service


def _seed_core_helper_fixtures(db: Session) -> dict:
    """Seed company, contact, customer, agents, leads, and admin for Checkpoint 1 tests."""
    company = Company(name="Core Helper Corp", is_active=True)
    db.add(company)
    db.flush()

    pw = hash_password("CoreHelper!123")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="Helper Customer",
        email="customer@corehelpers.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=True,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="Helper Contact",
        email="customer@corehelpers.com",
    )
    unlinked_contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=None,
        full_name="Unlinked Contact",
        email="unlinked@corehelpers.com",
    )

    agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="Agent One",
        email="agent1@corehelpers.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_unavail = user_repository.create(
        db,
        company_id=None,
        full_name="Agent Unavailable",
        email="agent-unavail@corehelpers.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    agent_inactive = user_repository.create(
        db,
        company_id=None,
        full_name="Agent Inactive",
        email="agent-inactive@corehelpers.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=False,
        is_available_for_assignment=True,
    )
    agent_2 = user_repository.create(
        db,
        company_id=None,
        full_name="Agent Two",
        email="agent2@corehelpers.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )

    lead_1 = user_repository.create(
        db,
        company_id=None,
        full_name="Lead Active 1",
        email="lead1@corehelpers.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead_2 = user_repository.create(
        db,
        company_id=None,
        full_name="Lead Active 2",
        email="lead2@corehelpers.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead_inactive = user_repository.create(
        db,
        company_id=None,
        full_name="Lead Inactive",
        email="lead-inactive@corehelpers.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_active=False,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Core Admin",
        email="admin@corehelpers.com",
        password_hash=pw,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    db.commit()

    return {
        "company": company,
        "customer": customer,
        "contact": contact,
        "unlinked_contact": unlinked_contact,
        "agent_1": agent_1,
        "agent_unavail": agent_unavail,
        "agent_inactive": agent_inactive,
        "agent_2": agent_2,
        "lead_1": lead_1,
        "lead_2": lead_2,
        "lead_inactive": lead_inactive,
        "admin": admin,
    }


def _make_ticket(
    db: Session,
    fx: dict,
    *,
    priority: TicketPriority = TicketPriority.HIGH,
    status: TicketStatus = TicketStatus.NEW,
    assigned_to_id: int | None = None,
    now: datetime,
    contact_id: int | None = None,
) -> Ticket:
    """Create a Ticket row using sla_service.build_initial_sla_fields."""
    sla_fields = sla_service.build_initial_sla_fields(db, priority=priority, now=now)
    ticket = ticket_repository.create(
        db,
        company_id=fx["company"].id,
        contact_id=contact_id or fx["contact"].id,
        created_by_user_id=fx["customer"].id,
        assigned_to_id=assigned_to_id,
        title="Core helper test ticket",
        description="Testing SLA, assignment, and notifications.",
        category=TicketCategory.TECHNICAL,
        priority=priority,
        status=status,
        created_at=now,
        **sla_fields,
    )
    return ticket


def test_sla_service_calculations_pause_resume_and_priority_changes(
    db_session: Session,
) -> None:
    """Verify SLA snapshots, pause/resume preservation, priority shifts, and completions."""
    fx = _seed_core_helper_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(days=3)

    # 1. Initial SLA policy snapshot for all priorities
    for priority, expected_fr, expected_res in (
        (TicketPriority.URGENT, 60, 240),
        (TicketPriority.HIGH, 240, 1440),
        (TicketPriority.MEDIUM, 480, 2880),
        (TicketPriority.LOW, 1440, 4320),
    ):
        fields = sla_service.build_initial_sla_fields(db_session, priority=priority, now=t0)
        assert fields["first_response_target_minutes"] == expected_fr
        assert fields["resolution_target_minutes"] == expected_res
        assert fields["first_response_due_at"] == t0 + timedelta(minutes=expected_fr)
        assert fields["resolution_due_at"] == t0 + timedelta(minutes=expected_res)

    ticket = _make_ticket(
        db_session,
        fx,
        priority=TicketPriority.HIGH,
        status=TicketStatus.OPEN,
        assigned_to_id=fx["agent_1"].id,
        now=t0,
    )
    assert ticket.sla_started_at == t0
    assert ticket.first_response_due_at == t0 + timedelta(minutes=240)
    assert ticket.resolution_due_at == t0 + timedelta(minutes=1440)

    # 2. Pause at t0 + 60m (180m active FR time left)
    t_pause1 = t0 + timedelta(minutes=60)
    pause_updates = sla_service.pause_sla_in_tx(
        db_session,
        ticket,
        paused_at=t_pause1,
        paused_by_user_id=fx["agent_1"].id,
    )
    ticket.status = TicketStatus.WAITING_ON_CUSTOMER.value
    ticket.sla_paused_at = pause_updates["sla_paused_at"]
    db_session.flush()

    # Duplicate pause while already paused must be rejected
    with pytest.raises(BusinessRuleError) as exc_paused:
        sla_service.pause_sla_in_tx(
            db_session,
            ticket,
            paused_at=t_pause1 + timedelta(minutes=5),
            paused_by_user_id=fx["agent_1"].id,
        )
    assert exc_paused.value.code == "SLA_ALREADY_PAUSED"

    # 3. Priority change DURING active pause (High -> Medium: 480m FR / 2880m RES)
    # Active pause interval is NOT double-counted; waiting_paused_seconds stays 0 until resume.
    prio_during_pause = sla_service.recalculate_deadlines_for_priority(
        db_session,
        ticket,
        new_priority=TicketPriority.MEDIUM,
    )
    assert ticket.sla_started_at == t0
    assert prio_during_pause["first_response_target_minutes"] == 480
    assert prio_during_pause["resolution_target_minutes"] == 2880
    assert prio_during_pause["first_response_due_at"] == t0 + timedelta(minutes=480)
    assert prio_during_pause["resolution_due_at"] == t0 + timedelta(minutes=2880)

    ticket.priority = TicketPriority.MEDIUM.value
    ticket.sla_policy_id = prio_during_pause["sla_policy_id"]
    ticket.first_response_target_minutes = prio_during_pause["first_response_target_minutes"]
    ticket.resolution_target_minutes = prio_during_pause["resolution_target_minutes"]
    ticket.first_response_due_at = prio_during_pause["first_response_due_at"]
    ticket.resolution_due_at = prio_during_pause["resolution_due_at"]
    db_session.flush()

    # 4. Resume at t0 + 180m (120m = 7200s paused).
    # Active elapsed before pause was 60m; under Medium (480m FR), 420m must remain at t0+180m.
    t_resume1 = t0 + timedelta(minutes=180)
    resume_updates = sla_service.resume_sla_in_tx(
        db_session,
        ticket,
        resumed_at=t_resume1,
        resumed_by_user_id=None,
    )
    assert resume_updates["sla_paused_at"] is None
    assert resume_updates["waiting_paused_seconds"] == 7200
    assert resume_updates["first_response_due_at"] == t0 + timedelta(minutes=600)
    assert resume_updates["first_response_due_at"] - t_resume1 == timedelta(minutes=420)
    assert resume_updates["resolution_due_at"] == t0 + timedelta(minutes=3000)

    ticket.status = TicketStatus.IN_PROGRESS.value
    ticket.sla_paused_at = None
    ticket.waiting_paused_seconds = resume_updates["waiting_paused_seconds"]
    ticket.first_response_due_at = resume_updates["first_response_due_at"]
    ticket.resolution_due_at = resume_updates["resolution_due_at"]
    db_session.flush()

    # Resume when not paused must fail cleanly
    with pytest.raises(BusinessRuleError) as exc_not_paused:
        sla_service.resume_sla_in_tx(
            db_session,
            ticket,
            resumed_at=t_resume1 + timedelta(minutes=1),
            resumed_by_user_id=None,
        )
    assert exc_not_paused.value.code == "SLA_NOT_PAUSED"

    # 5. Priority change AFTER resuming (Medium -> Urgent: 60m FR / 240m RES)
    # Preserves sla_started_at=t0 and waiting_paused_seconds=7200.
    prio_after_resume = sla_service.recalculate_deadlines_for_priority(
        db_session,
        ticket,
        new_priority=TicketPriority.URGENT,
    )
    assert prio_after_resume["first_response_due_at"] == t0 + timedelta(minutes=60, seconds=7200)
    assert prio_after_resume["resolution_due_at"] == t0 + timedelta(minutes=240, seconds=7200)
    ticket.priority = TicketPriority.URGENT.value
    ticket.sla_policy_id = prio_after_resume["sla_policy_id"]
    ticket.first_response_target_minutes = prio_after_resume["first_response_target_minutes"]
    ticket.resolution_target_minutes = prio_after_resume["resolution_target_minutes"]
    ticket.first_response_due_at = prio_after_resume["first_response_due_at"]
    ticket.resolution_due_at = prio_after_resume["resolution_due_at"]
    db_session.flush()

    # 6. Second pause/resume cycle (30m = 1800s -> total waiting_paused_seconds = 9000)
    t_pause2 = t0 + timedelta(minutes=200)
    sla_service.pause_sla_in_tx(
        db_session, ticket, paused_at=t_pause2, paused_by_user_id=fx["agent_1"].id
    )
    ticket.status = TicketStatus.WAITING_ON_CUSTOMER.value
    ticket.sla_paused_at = t_pause2
    db_session.flush()

    t_resume2 = t0 + timedelta(minutes=230)
    res2 = sla_service.resume_sla_in_tx(
        db_session, ticket, resumed_at=t_resume2, resumed_by_user_id=None
    )
    assert res2["waiting_paused_seconds"] == 9000
    assert res2["first_response_due_at"] == t0 + timedelta(minutes=60, seconds=9000)
    assert res2["resolution_due_at"] == t0 + timedelta(minutes=240, seconds=9000)
    ticket.status = TicketStatus.IN_PROGRESS.value
    ticket.sla_paused_at = None
    ticket.waiting_paused_seconds = res2["waiting_paused_seconds"]
    ticket.first_response_due_at = res2["first_response_due_at"]
    ticket.resolution_due_at = res2["resolution_due_at"]

    # 7. First-response SLA completed -> priority change must NOT alter first_response_due_at
    fr_completed_due = ticket.first_response_due_at
    ticket.first_responded_at = t0 + timedelta(minutes=190)
    prio_after_fr = sla_service.recalculate_deadlines_for_priority(
        db_session,
        ticket,
        new_priority=TicketPriority.LOW,
    )
    assert "first_response_due_at" not in prio_after_fr
    assert prio_after_fr["resolution_due_at"] == t0 + timedelta(minutes=4320, seconds=9000)
    ticket.priority = TicketPriority.LOW.value
    ticket.sla_policy_id = prio_after_fr["sla_policy_id"]
    ticket.first_response_target_minutes = prio_after_fr["first_response_target_minutes"]
    ticket.resolution_target_minutes = prio_after_fr["resolution_target_minutes"]
    ticket.resolution_due_at = prio_after_fr["resolution_due_at"]
    assert ticket.first_response_due_at == fr_completed_due

    # 8. Reopen SLA adjustment shifts resolution_due_at only & tracks resolved_paused_seconds
    t_resolved = t0 + timedelta(minutes=300)
    ticket.status = TicketStatus.RESOLVED.value
    ticket.resolved_at = t_resolved
    db_session.flush()

    # Priority change while Resolved must NOT alter either completed deadline
    prio_while_resolved = sla_service.recalculate_deadlines_for_priority(
        db_session,
        ticket,
        new_priority=TicketPriority.HIGH,
    )
    assert "first_response_due_at" not in prio_while_resolved
    assert "resolution_due_at" not in prio_while_resolved

    # Reopen timestamp earlier than resolved_at must be rejected safely
    with pytest.raises(ValueError, match="precede resolved_at"):
        sla_service.apply_reopen_sla_adjustment(
            ticket,
            reopened_at=t_resolved - timedelta(minutes=1),
        )

    # Attempting to resume SLA while ticket has sla_paused_at set but no active pause row raises SLA_PAUSE_MISSING
    ticket.sla_paused_at = t_resolved - timedelta(minutes=10)
    with pytest.raises(BusinessRuleError) as exc_pause_missing:
        sla_service.resume_sla_in_tx(
            db_session,
            ticket,
            resumed_at=t_resolved,
            resumed_by_user_id=None,
        )
    assert exc_pause_missing.value.code == "SLA_PAUSE_MISSING"
    ticket.sla_paused_at = None

    reopen_at = t_resolved + timedelta(days=1)
    reopen_adj = sla_service.apply_reopen_sla_adjustment(ticket, reopened_at=reopen_at)
    assert reopen_adj["resolved_paused_seconds"] == 86400
    assert reopen_adj["resolution_due_at"] == ticket.resolution_due_at + timedelta(days=1)
    assert reopen_adj["resolved_at"] is None
    assert ticket.waiting_paused_seconds == 9000
    assert ticket.first_response_due_at == fr_completed_due

    # Priority change after reopen preserves both waiting_paused_seconds and resolved_paused_seconds
    ticket.status = TicketStatus.OPEN.value
    ticket.resolved_at = None
    ticket.resolved_paused_seconds = reopen_adj["resolved_paused_seconds"]
    ticket.resolution_due_at = reopen_adj["resolution_due_at"]
    prio_after_reopen = sla_service.recalculate_deadlines_for_priority(
        db_session,
        ticket,
        new_priority=TicketPriority.HIGH,
    )
    assert "first_response_due_at" not in prio_after_reopen
    assert prio_after_reopen["resolution_due_at"] == (
        t0 + timedelta(minutes=1440, seconds=9000 + 86400)
    )


def test_round_robin_assignment_rotation_wrap_around_and_empty_pool(
    db_session: Session,
) -> None:
    """Verify deterministic FOR UPDATE round-robin, ineligible skipping, wrap, and empty pool."""
    fx = _seed_core_helper_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(hours=2)

    # Reset singleton pointer explicitly for deterministic test isolation
    state = round_robin_repository.get_state_for_update(db_session)
    round_robin_repository.update_last_assigned(db_session, state, None, updated_at=t0)
    db_session.commit()

    # Eligible pool ordered by id ASC should be [agent_1, agent_2]
    # (agent_unavail has is_available_for_assignment=False; agent_inactive has is_active=False)
    t1 = _make_ticket(db_session, fx, now=t0)
    assigned_1 = assignment_service.assign_ticket_round_robin_in_tx(db_session, t1, now=t0)
    assert assigned_1 == fx["agent_1"].id
    assert t1.assigned_to_id == fx["agent_1"].id
    assert t1.status == TicketStatus.OPEN.value

    t2 = _make_ticket(db_session, fx, now=t0 + timedelta(minutes=1))
    assigned_2 = assignment_service.assign_ticket_round_robin_in_tx(
        db_session, t2, now=t0 + timedelta(minutes=1)
    )
    assert assigned_2 == fx["agent_2"].id

    # Third assignment wraps back to agent_1
    t3 = _make_ticket(db_session, fx, now=t0 + timedelta(minutes=2))
    assigned_3 = assignment_service.assign_ticket_round_robin_in_tx(
        db_session, t3, now=t0 + timedelta(minutes=2)
    )
    assert assigned_3 == fx["agent_1"].id

    # Verify history, assignment record, singleton pointer, and TICKET_ASSIGNED notification
    state_after = db_session.get(RoundRobinState, 1)
    assert state_after is not None and state_after.last_assigned_agent_id == fx["agent_1"].id

    t1_history = ticket_status_history_repository.list_for_ticket(db_session, t1.id)
    assert len(t1_history) == 1
    assert t1_history[0].from_status == TicketStatus.NEW.value
    assert t1_history[0].to_status == TicketStatus.OPEN.value
    assert t1_history[0].change_source == StatusChangeSource.SYSTEM_AUTO_ASSIGN.value
    assert t1_history[0].changed_by_user_id is None

    t1_assigns = ticket_assignment_repository.list_for_ticket(db_session, t1.id)
    assert len(t1_assigns) == 1
    assert t1_assigns[0].assignment_type == AssignmentType.ROUND_ROBIN.value
    assert t1_assigns[0].assigned_to_id == fx["agent_1"].id

    notifs_t1 = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == t1.id,
                Notification.event_type == NotificationEventType.TICKET_ASSIGNED.value,
            )
        ).all()
    )
    assert len(notifs_t1) == 1
    assert notifs_t1[0].recipient_user_id == fx["agent_1"].id

    # Empty eligible pool leaves ticket New & unassigned and keeps pointer unchanged
    fx["agent_1"].is_available_for_assignment = False
    fx["agent_2"].is_available_for_assignment = False
    db_session.flush()

    t4 = _make_ticket(db_session, fx, now=t0 + timedelta(minutes=3))
    assigned_4 = assignment_service.assign_ticket_round_robin_in_tx(
        db_session, t4, now=t0 + timedelta(minutes=3)
    )
    assert assigned_4 is None
    assert t4.assigned_to_id is None
    assert t4.status == TicketStatus.NEW.value
    assert ticket_assignment_repository.list_for_ticket(db_session, t4.id) == []
    assert db_session.get(RoundRobinState, 1).last_assigned_agent_id == fx["agent_1"].id


def test_manual_assignment_rules_and_unavailable_agent_support(
    db_session: Session,
) -> None:
    """Verify RBAC, unavailable-agent allowance, ALREADY_ASSIGNED, Resolved/Closed blocks, and OCC."""
    fx = _seed_core_helper_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(hours=1)
    ticket = _make_ticket(db_session, fx, status=TicketStatus.NEW, now=t0)
    db_session.commit()

    # Customer & Support Agent callers cannot manually assign
    for forbidden_actor in (fx["customer"], fx["agent_1"]):
        with pytest.raises(ForbiddenError):
            assignment_service.assign_ticket_manually(
                db_session,
                ticket.id,
                TicketAssignRequest(version=1, assigned_to_id=fx["agent_1"].id),
                acting_user=forbidden_actor,
            )

    # Inactive Team Lead is also blocked
    with pytest.raises(ForbiddenError):
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=1, assigned_to_id=fx["agent_1"].id),
            acting_user=fx["lead_inactive"],
        )

    # Team Lead can assign a New ticket to an active UNAVAILABLE Support Agent -> moves to Open
    res1 = assignment_service.assign_ticket_manually(
        db_session,
        ticket.id,
        TicketAssignRequest(version=1, assigned_to_id=fx["agent_unavail"].id),
        acting_user=fx["lead_1"],
    )
    assert res1.assigned_to_id == fx["agent_unavail"].id
    assert res1.status == TicketStatus.OPEN
    assert res1.version == 2

    # Assigning again to the SAME current assignee raises 422 ALREADY_ASSIGNED
    with pytest.raises(BusinessRuleError) as exc_same:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=2, assigned_to_id=fx["agent_unavail"].id),
            acting_user=fx["admin"],
        )
    assert exc_same.value.code == "ALREADY_ASSIGNED"

    # Stale version raises 409 Conflict
    with pytest.raises(ConflictError) as exc_stale:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=1, assigned_to_id=fx["agent_1"].id),
            acting_user=fx["admin"],
        )
    assert exc_stale.value.code == "STALE_VERSION"

    # Inactive agent & non-Support-Agent targets rejected; missing user -> 404
    with pytest.raises(BusinessRuleError) as exc_inact:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=2, assigned_to_id=fx["agent_inactive"].id),
            acting_user=fx["admin"],
        )
    assert exc_inact.value.code == "INVALID_ASSIGNEE"

    with pytest.raises(BusinessRuleError) as exc_role:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=2, assigned_to_id=fx["lead_1"].id),
            acting_user=fx["admin"],
        )
    assert exc_role.value.code == "INVALID_ASSIGNEE"

    with pytest.raises(NotFoundError):
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=2, assigned_to_id=99999999),
            acting_user=fx["admin"],
        )

    # Admin reassigns to agent_1: closes prior assignment and opens new manual assignment
    res2 = assignment_service.assign_ticket_manually(
        db_session,
        ticket.id,
        TicketAssignRequest(version=2, assigned_to_id=fx["agent_1"].id),
        acting_user=fx["admin"],
    )
    assert res2.assigned_to_id == fx["agent_1"].id
    assert res2.version == 3
    history_assigns = ticket_assignment_repository.list_for_ticket(db_session, ticket.id)
    assert len(history_assigns) == 2
    assert history_assigns[0].ended_at is not None
    assert history_assigns[1].ended_at is None
    assert history_assigns[1].assignment_type == AssignmentType.MANUAL.value
    assert history_assigns[1].assigned_by_user_id == fx["admin"].id

    # Resolved and Closed tickets reject manual assignment with 422 INVALID_TICKET_STATUS
    loaded_ticket = ticket_repository.get_by_id(db_session, ticket.id, populate_existing=True)
    assert loaded_ticket is not None
    loaded_ticket.status = TicketStatus.RESOLVED.value
    loaded_ticket.resolved_at = t0 + timedelta(minutes=30)
    db_session.commit()

    with pytest.raises(BusinessRuleError) as exc_resolved:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=3, assigned_to_id=fx["agent_2"].id),
            acting_user=fx["lead_1"],
        )
    assert exc_resolved.value.code == "INVALID_TICKET_STATUS"

    loaded_ticket = ticket_repository.get_by_id(db_session, ticket.id, populate_existing=True)
    assert loaded_ticket is not None
    loaded_ticket.status = TicketStatus.CLOSED.value
    loaded_ticket.closed_at = t0 + timedelta(minutes=40)
    db_session.commit()

    with pytest.raises(BusinessRuleError) as exc_closed:
        assignment_service.assign_ticket_manually(
            db_session,
            ticket.id,
            TicketAssignRequest(version=3, assigned_to_id=fx["agent_2"].id),
            acting_user=fx["lead_1"],
        )
    assert exc_closed.value.code == "INVALID_TICKET_STATUS"


def test_notification_service_events_and_deduplication(db_session: Session) -> None:
    """Verify NEW_TICKET, TICKET_ASSIGNED, TICKET_REPLY recipients and dedup protection."""
    fx = _seed_core_helper_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(hours=1)

    unassigned_ticket = _make_ticket(db_session, fx, status=TicketStatus.NEW, now=t0)
    assigned_ticket = _make_ticket(
        db_session,
        fx,
        status=TicketStatus.OPEN,
        assigned_to_id=fx["agent_1"].id,
        now=t0,
    )
    unlinked_ticket = _make_ticket(
        db_session,
        fx,
        status=TicketStatus.OPEN,
        assigned_to_id=fx["agent_1"].id,
        now=t0,
        contact_id=fx["unlinked_contact"].id,
    )

    # 1. NEW_TICKET notifies active Team Leads only & deduplicates
    lead_notified = notification_service.notify_new_ticket_in_tx(
        db_session, unassigned_ticket, now=t0
    )
    assert set(lead_notified) == {fx["lead_1"].id, fx["lead_2"].id}
    assert notification_service.notify_new_ticket_in_tx(
        db_session, unassigned_ticket, now=t0
    ) == []

    # 2. TICKET_ASSIGNED notifies assignee & deduplicates per assignment_id,
    #    while a second assignment_id to the same agent generates its own notification.
    assign_row = ticket_assignment_repository.create(
        db_session,
        ticket_id=assigned_ticket.id,
        assigned_to_id=fx["agent_1"].id,
        assigned_by_user_id=fx["lead_1"].id,
        assignment_type=AssignmentType.MANUAL,
        assigned_at=t0,
    )
    assert (
        notification_service.notify_ticket_assigned_in_tx(
            db_session,
            assigned_ticket,
            assignee_id=fx["agent_1"].id,
            assignment_id=assign_row.id,
            now=t0,
        )
        is True
    )
    assert (
        notification_service.notify_ticket_assigned_in_tx(
            db_session,
            assigned_ticket,
            assignee_id=fx["agent_1"].id,
            assignment_id=assign_row.id,
            now=t0,
        )
        is False
    )

    ticket_assignment_repository.close_active_for_ticket(
        db_session,
        assigned_ticket.id,
        ended_at=t0 + timedelta(minutes=5),
    )
    assign_row_2 = ticket_assignment_repository.create(
        db_session,
        ticket_id=assigned_ticket.id,
        assigned_to_id=fx["agent_1"].id,
        assigned_by_user_id=fx["admin"].id,
        assignment_type=AssignmentType.MANUAL,
        assigned_at=t0 + timedelta(minutes=5),
    )
    assert assign_row_2.id != assign_row.id
    assert (
        notification_service.notify_ticket_assigned_in_tx(
            db_session,
            assigned_ticket,
            assignee_id=fx["agent_1"].id,
            assignment_id=assign_row_2.id,
            now=t0 + timedelta(minutes=5),
        )
        is True
    )
    assigned_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == assigned_ticket.id,
                Notification.event_type == NotificationEventType.TICKET_ASSIGNED.value,
                Notification.recipient_user_id == fx["agent_1"].id,
            )
        ).all()
    )
    assert len(assigned_notifs) == 2

    # 3. TICKET_REPLY:
    # (a) Customer reply on assigned ticket -> assigned agent only
    c_cust_assigned = ticket_comment_repository.create(
        db_session,
        ticket_id=assigned_ticket.id,
        author_id=fx["customer"].id,
        body="Customer follow-up",
        is_internal=False,
        created_at=t0,
    )
    assert notification_service.notify_ticket_reply_in_tx(
        db_session,
        assigned_ticket,
        author=fx["customer"],
        comment_id=c_cust_assigned.id,
        now=t0,
    ) == [fx["agent_1"].id]
    assert notification_service.notify_ticket_reply_in_tx(
        db_session,
        assigned_ticket,
        author=fx["customer"],
        comment_id=c_cust_assigned.id,
        now=t0,
    ) == []

    # (b) Customer reply on unassigned New ticket -> active Team Leads
    c_cust_unassigned = ticket_comment_repository.create(
        db_session,
        ticket_id=unassigned_ticket.id,
        author_id=fx["customer"].id,
        body="Any update on my New ticket?",
        is_internal=False,
        created_at=t0,
    )
    unassigned_reply_recipients = notification_service.notify_ticket_reply_in_tx(
        db_session,
        unassigned_ticket,
        author=fx["customer"],
        comment_id=c_cust_unassigned.id,
        now=t0,
    )
    assert set(unassigned_reply_recipients) == {fx["lead_1"].id, fx["lead_2"].id}

    # (c) Staff public reply -> linked Customer user; unlinked contact -> no recipient
    c_staff_linked = ticket_comment_repository.create(
        db_session,
        ticket_id=assigned_ticket.id,
        author_id=fx["agent_1"].id,
        body="We are investigating.",
        is_internal=False,
        created_at=t0,
    )
    assert notification_service.notify_ticket_reply_in_tx(
        db_session,
        assigned_ticket,
        author=fx["agent_1"],
        comment_id=c_staff_linked.id,
        now=t0,
    ) == [fx["customer"].id]

    c_staff_unlinked = ticket_comment_repository.create(
        db_session,
        ticket_id=unlinked_ticket.id,
        author_id=fx["agent_1"].id,
        body="Reply for unlinked contact.",
        is_internal=False,
        created_at=t0,
    )
    assert notification_service.notify_ticket_reply_in_tx(
        db_session,
        unlinked_ticket,
        author=fx["agent_1"],
        comment_id=c_staff_unlinked.id,
        now=t0,
    ) == []

    # (d) Customer reply when assigned Support Agent is inactive -> active Team Leads notified
    inactive_assigned_ticket = _make_ticket(
        db_session,
        fx,
        status=TicketStatus.OPEN,
        assigned_to_id=fx["agent_inactive"].id,
        now=t0,
    )
    c_cust_inactive_agent = ticket_comment_repository.create(
        db_session,
        ticket_id=inactive_assigned_ticket.id,
        author_id=fx["customer"].id,
        body="Customer reply while assigned agent is inactive",
        is_internal=False,
        created_at=t0,
    )
    inactive_fallback_recipients = notification_service.notify_ticket_reply_in_tx(
        db_session,
        inactive_assigned_ticket,
        author=fx["customer"],
        comment_id=c_cust_inactive_agent.id,
        now=t0,
    )
    assert set(inactive_fallback_recipients) == {fx["lead_1"].id, fx["lead_2"].id}
    assert fx["agent_inactive"].id not in inactive_fallback_recipients

    # (e) Staff public reply when linked Customer user is inactive -> no notification created
    inactive_customer = user_repository.create(
        db_session,
        company_id=fx["company"].id,
        full_name="Inactive Customer",
        email="inactive-cust@corehelpers.com",
        password_hash=fx["customer"].password_hash,
        role=UserRole.CUSTOMER,
        is_active=False,
        is_available_for_assignment=False,
    )
    inactive_cust_contact = contact_repository.create(
        db_session,
        company_id=fx["company"].id,
        user_id=inactive_customer.id,
        full_name="Inactive Customer Contact",
        email="inactive-cust@corehelpers.com",
    )
    inactive_cust_ticket = _make_ticket(
        db_session,
        fx,
        status=TicketStatus.OPEN,
        assigned_to_id=fx["agent_1"].id,
        now=t0,
        contact_id=inactive_cust_contact.id,
    )
    c_staff_inactive_cust = ticket_comment_repository.create(
        db_session,
        ticket_id=inactive_cust_ticket.id,
        author_id=fx["agent_1"].id,
        body="Staff reply to inactive customer account.",
        is_internal=False,
        created_at=t0,
    )
    assert (
        notification_service.notify_ticket_reply_in_tx(
            db_session,
            inactive_cust_ticket,
            author=fx["agent_1"],
            comment_id=c_staff_inactive_cust.id,
            now=t0,
        )
        == []
    )
    inactive_cust_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == inactive_cust_ticket.id,
                Notification.recipient_user_id == inactive_customer.id,
            )
        ).all()
    )
    assert inactive_cust_notifs == []
