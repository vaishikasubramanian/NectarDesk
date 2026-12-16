"""Repository and schema infrastructure tests for Module 4 Stage 4.2."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import (
    AiClassificationSource,
    AssignmentType,
    Company,
    Notification,
    NotificationEventType,
    SentimentLabel,
    StatusChangeSource,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.repositories import (
    contact_repository,
    notification_repository,
    round_robin_repository,
    sla_policy_repository,
    ticket_assignment_repository,
    ticket_comment_repository,
    ticket_repository,
    ticket_sla_pause_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas import (
    CustomerCommentCreateRequest,
    CustomerTicketCreateRequest,
    PublicCommentResponse,
    TicketAssignmentResponse,
    TicketAssignRequest,
    TicketCommentCreateRequest,
    TicketCommentResponse,
    TicketCreateRequest,
    TicketCustomerDetailResponse,
    TicketReopenRequest,
    TicketSlaPauseResponse,
    TicketStaffContactSummary,
    TicketStaffDetailResponse,
    TicketStaffSummaryResponse,
    TicketStatusHistoryResponse,
    TicketStatusTransitionRequest,
    TicketSummaryResponse,
    TicketUpdateRequest,
)


def _seed_ticket_repo_fixtures(db: Session) -> dict:
    """Create two companies, contacts, customers, agents, team leads, and SLA policies."""
    co_a = Company(name="Ticket Repo Alpha", is_active=True)
    co_b = Company(name="Ticket Repo Beta", is_active=True)
    db.add_all([co_a, co_b])
    db.flush()

    pw = hash_password("InfraTest!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Customer Alpha",
        email="cust-a@ticketrepo.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="Customer Beta",
        email="cust-b@ticketrepo.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_a1 = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Alice Contact",
        email="cust-a@ticketrepo.com",
    )
    contact_a2 = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=None,
        full_name="Aaron Unlinked",
        email="aaron@ticketrepo.com",
    )
    contact_b = contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Bob Contact",
        email="cust-b@ticketrepo.com",
    )

    avail_agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="Available Agent 1",
        email="avail1@ticketrepo.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=True,
    )
    unavail_agent = user_repository.create(
        db,
        company_id=None,
        full_name="Unavailable Active Agent",
        email="unavail@ticketrepo.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=False,
    )
    inactive_avail_agent = user_repository.create(
        db,
        company_id=None,
        full_name="Inactive Agent",
        email="inactive-ag@ticketrepo.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=False,
        is_available_for_assignment=True,
    )
    avail_agent_2 = user_repository.create(
        db,
        company_id=None,
        full_name="Available Agent 2",
        email="avail2@ticketrepo.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=True,
    )
    lead_active = user_repository.create(
        db,
        company_id=None,
        full_name="Active Lead",
        email="lead-active@ticketrepo.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    lead_inactive = user_repository.create(
        db,
        company_id=None,
        full_name="Inactive Lead",
        email="lead-inactive@ticketrepo.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_active=False,
        is_available_for_assignment=False,
    )
    high_policy = sla_policy_repository.get_by_priority(db, TicketPriority.HIGH)
    assert high_policy is not None
    db.flush()

    return {
        "co_a": co_a,
        "co_b": co_b,
        "cust_a": cust_a,
        "cust_b": cust_b,
        "contact_a1": contact_a1,
        "contact_a2": contact_a2,
        "contact_b": contact_b,
        "avail_agent_1": avail_agent_1,
        "unavail_agent": unavail_agent,
        "inactive_avail_agent": inactive_avail_agent,
        "avail_agent_2": avail_agent_2,
        "lead_active": lead_active,
        "lead_inactive": lead_inactive,
        "high_policy": high_policy,
    }


def test_round_robin_and_user_pool_repository_helpers(db_session: Session) -> None:
    """Verify singleton round_robin_state lock/update and Support Agent/Lead queries."""
    fx = _seed_ticket_repo_fixtures(db_session)
    now = datetime.now(UTC)

    eligible_ids = user_repository.get_round_robin_eligible_agent_ids(db_session)
    assert eligible_ids == [fx["avail_agent_1"].id, fx["avail_agent_2"].id]
    assert fx["unavail_agent"].id not in eligible_ids
    assert fx["inactive_avail_agent"].id not in eligible_ids

    # Manual assignment target lookup permits active Support Agent with is_available=False
    manual_target = user_repository.get_active_support_agent_for_update(
        db_session,
        fx["unavail_agent"].id,
    )
    assert manual_target is not None
    assert manual_target.id == fx["unavail_agent"].id

    # Excludes inactive agents and non-Support Agent roles
    assert (
        user_repository.get_active_support_agent_for_update(
            db_session,
            fx["inactive_avail_agent"].id,
        )
        is None
    )
    assert (
        user_repository.get_active_support_agent_for_update(
            db_session,
            fx["lead_active"].id,
        )
        is None
    )

    lead_ids = user_repository.get_active_team_lead_ids(db_session)
    assert lead_ids == [fx["lead_active"].id]

    rr_state = round_robin_repository.get_state_for_update(db_session)
    assert rr_state.id == 1
    assert rr_state.last_assigned_agent_id is None

    updated = round_robin_repository.update_last_assigned(
        db_session,
        rr_state,
        fx["avail_agent_1"].id,
        updated_at=now,
    )
    assert updated.last_assigned_agent_id == fx["avail_agent_1"].id
    assert updated.updated_at == now


def test_ticket_repository_crud_filtering_and_versioned_updates(db_session: Session) -> None:
    """Verify Ticket create, relation loading, explicit filtering, and versioned update allowlist."""
    fx = _seed_ticket_repo_fixtures(db_session)
    policy = fx["high_policy"]
    t0 = datetime.now(UTC) - timedelta(minutes=10)

    t1 = ticket_repository.create(
        db_session,
        company_id=fx["co_a"].id,
        contact_id=fx["contact_a1"].id,
        created_by_user_id=fx["cust_a"].id,
        assigned_to_id=fx["avail_agent_1"].id,
        sla_policy_id=policy.id,
        title="SSO_100% Login Error",
        description="Users see 500 on SSO redirect.",
        category=TicketCategory.TECHNICAL,
        priority=TicketPriority.HIGH,
        status=TicketStatus.OPEN,
        sla_started_at=t0,
        first_response_target_minutes=policy.first_response_minutes,
        resolution_target_minutes=policy.resolution_minutes,
        first_response_due_at=t0 + timedelta(minutes=policy.first_response_minutes),
        resolution_due_at=t0 + timedelta(minutes=policy.resolution_minutes),
        created_at=t0,
    )
    t2 = ticket_repository.create(
        db_session,
        company_id=fx["co_a"].id,
        contact_id=fx["contact_a2"].id,
        created_by_user_id=fx["lead_active"].id,
        assigned_to_id=None,
        sla_policy_id=policy.id,
        title="Invoice formatting request",
        description="Need custom PDF footer.",
        category=TicketCategory.BILLING,
        priority=TicketPriority.MEDIUM,
        status=TicketStatus.NEW,
        sla_started_at=t0 + timedelta(minutes=2),
        first_response_target_minutes=480,
        resolution_target_minutes=2880,
        first_response_due_at=t0 + timedelta(hours=8),
        resolution_due_at=t0 + timedelta(hours=48),
        created_at=t0 + timedelta(minutes=2),
    )
    t3 = ticket_repository.create(
        db_session,
        company_id=fx["co_b"].id,
        contact_id=fx["contact_b"].id,
        created_by_user_id=fx["cust_b"].id,
        assigned_to_id=fx["avail_agent_2"].id,
        sla_policy_id=policy.id,
        title="Beta urgent outage",
        description="Service unavailable 100 times.",
        category=TicketCategory.BUG,
        priority=TicketPriority.URGENT,
        status=TicketStatus.IN_PROGRESS,
        sla_started_at=t0 + timedelta(minutes=4),
        first_response_target_minutes=60,
        resolution_target_minutes=240,
        first_response_due_at=t0 + timedelta(hours=1),
        resolution_due_at=t0 + timedelta(hours=4),
        created_at=t0 + timedelta(minutes=4),
    )
    t3.first_response_breached_at = t0 + timedelta(hours=2)
    t3.is_urgent_or_angry = True
    db_session.flush()

    # Relation eager-loading and FOR UPDATE lock work cleanly
    loaded = ticket_repository.get_by_id(db_session, t1.id, with_relations=True)
    assert loaded is not None
    assert loaded.company.id == fx["co_a"].id
    assert loaded.contact.id == fx["contact_a1"].id
    assert loaded.assigned_to_user is not None
    assert loaded.assigned_to_user.id == fx["avail_agent_1"].id

    locked = ticket_repository.get_by_id_for_update(db_session, t2.id, with_relations=True)
    assert locked is not None
    assert locked.assigned_to_user is None
    assert locked.company.id == fx["co_a"].id

    # Explicit scope & queue filters
    co_a_items, co_a_total = ticket_repository.list_filtered(
        db_session,
        company_id=fx["co_a"].id,
    )
    assert co_a_total == 2
    assert [t.id for t in co_a_items] == [t2.id, t1.id]

    agent1_items, agent1_total = ticket_repository.list_filtered(
        db_session,
        assigned_to_id=fx["avail_agent_1"].id,
    )
    assert agent1_total == 1
    assert agent1_items[0].id == t1.id

    unassigned_items, unassigned_total = ticket_repository.list_filtered(
        db_session,
        unassigned_only=True,
    )
    assert unassigned_total == 1
    assert unassigned_items[0].id == t2.id

    contact_items, contact_total = ticket_repository.list_filtered(
        db_session,
        contact_id=fx["contact_a2"].id,
    )
    assert contact_total == 1
    assert contact_items[0].id == t2.id

    breached_items, breached_total = ticket_repository.list_filtered(
        db_session,
        sla_breached=True,
        is_urgent_or_angry=True,
    )
    assert breached_total == 1
    assert breached_items[0].id == t3.id

    # Wildcard escaping matches "100%" literally (not "100 times" in t3)
    search_items, search_total = ticket_repository.list_filtered(
        db_session,
        search="100%",
    )
    assert search_total == 1
    assert search_items[0].id == t1.id

    # Pagination
    paged_items, paged_total = ticket_repository.list_filtered(
        db_session,
        limit=2,
        offset=1,
    )
    assert paged_total == 3
    assert [t.id for t in paged_items] == [t2.id, t1.id]

    # Optimistic concurrency update: allowed fields succeed & increment version
    t_upd = datetime.now(UTC)
    ok = ticket_repository.update_with_version(
        db_session,
        ticket_id=t1.id,
        expected_version=1,
        values={"title": "Updated SSO Title", "category": TicketCategory.ACCOUNT},
        updated_at=t_upd,
    )
    assert ok is True

    refreshed = ticket_repository.get_by_id(
        db_session,
        t1.id,
        with_relations=True,
        populate_existing=True,
    )
    assert refreshed is not None
    assert refreshed.version == 2
    assert refreshed.title == "Updated SSO Title"
    assert refreshed.category == TicketCategory.ACCOUNT.value
    assert refreshed.updated_at == t_upd

    # Stale version fails cleanly
    stale_ok = ticket_repository.update_with_version(
        db_session,
        ticket_id=t1.id,
        expected_version=1,
        values={"title": "Stale Overwrite Attempt"},
        updated_at=t_upd,
    )
    assert stale_ok is False
    refreshed_after_stale = ticket_repository.get_by_id(db_session, t1.id, populate_existing=True)
    assert refreshed_after_stale is not None
    assert refreshed_after_stale.version == 2
    assert refreshed_after_stale.title == "Updated SSO Title"

    # Disallowed / protected fields and empty update payloads raise ValueError
    with pytest.raises(ValueError):
        ticket_repository.update_with_version(
            db_session,
            ticket_id=t1.id,
            expected_version=2,
            values={},
            updated_at=t_upd,
        )

    for forbidden_key, forbidden_val in (
        ("id", 999),
        ("company_id", fx["co_b"].id),
        ("contact_id", fx["contact_b"].id),
        ("created_by_user_id", fx["cust_b"].id),
        ("version", 99),
        ("sla_started_at", t_upd),
        ("created_at", t_upd),
        ("updated_at", t_upd),
        ("nonexistent_column", "x"),
    ):
        with pytest.raises(ValueError):
            ticket_repository.update_with_version(
                db_session,
                ticket_id=t1.id,
                expected_version=2,
                values={forbidden_key: forbidden_val},
                updated_at=t_upd,
            )


def _create_sample_ticket_for_children(db: Session, fx: dict, now: datetime):
    """Create a single baseline ticket for testing child repositories."""
    policy = fx["high_policy"]
    return ticket_repository.create(
        db,
        company_id=fx["co_a"].id,
        contact_id=fx["contact_a1"].id,
        created_by_user_id=fx["cust_a"].id,
        assigned_to_id=fx["avail_agent_1"].id,
        sla_policy_id=policy.id,
        title="Child Repository Verification Ticket",
        description="Testing child assignment, comment, history, pause, notification repos.",
        category=TicketCategory.TECHNICAL,
        priority=TicketPriority.HIGH,
        status=TicketStatus.OPEN,
        sla_started_at=now,
        first_response_target_minutes=policy.first_response_minutes,
        resolution_target_minutes=policy.resolution_minutes,
        first_response_due_at=now + timedelta(minutes=policy.first_response_minutes),
        resolution_due_at=now + timedelta(minutes=policy.resolution_minutes),
        created_at=now,
    )


def test_ticket_assignment_and_sla_pause_repositories(db_session: Session) -> None:
    """Verify active interval closing/flushing, timestamp order guards, and history."""
    fx = _seed_ticket_repo_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    ticket = _create_sample_ticket_for_children(db_session, fx, t0)

    # 1. Active assignment lifecycle
    a1 = ticket_assignment_repository.create(
        db_session,
        ticket_id=ticket.id,
        assigned_to_id=fx["avail_agent_1"].id,
        assigned_by_user_id=None,
        assignment_type=AssignmentType.ROUND_ROBIN,
        assigned_at=t0,
    )
    assert ticket_assignment_repository.get_active_for_ticket(db_session, ticket.id) is not None

    # Creating a second active assignment without closing hits uq_ticket_active_assignment
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            ticket_assignment_repository.create(
                db_session,
                ticket_id=ticket.id,
                assigned_to_id=fx["avail_agent_2"].id,
                assigned_by_user_id=fx["lead_active"].id,
                assignment_type=AssignmentType.MANUAL,
                assigned_at=t0 + timedelta(minutes=1),
            )

    # Reversed ended_at < assigned_at is explicitly rejected
    with pytest.raises(ValueError):
        ticket_assignment_repository.close_active_for_ticket(
            db_session,
            ticket.id,
            ended_at=t0 - timedelta(seconds=1),
        )

    # Closing and flushing clears active slot, allowing replacement active assignment
    t_reassign = t0 + timedelta(minutes=5)
    closed_a1 = ticket_assignment_repository.close_active_for_ticket(
        db_session,
        ticket.id,
        ended_at=t_reassign,
    )
    assert closed_a1 is not None and closed_a1.id == a1.id
    assert closed_a1.ended_at == t_reassign

    a2 = ticket_assignment_repository.create(
        db_session,
        ticket_id=ticket.id,
        assigned_to_id=fx["unavail_agent"].id,
        assigned_by_user_id=fx["lead_active"].id,
        assignment_type=AssignmentType.MANUAL,
        assigned_at=t_reassign,
    )
    history = ticket_assignment_repository.list_for_ticket(db_session, ticket.id)
    assert [item.id for item in history] == [a1.id, a2.id]
    assert history[1].assigned_to_user.id == fx["unavail_agent"].id
    assert history[1].assigned_by_user is not None

    # 2. SLA pause/resume lifecycle & strict timestamp ordering
    t_pause_1 = t0 + timedelta(minutes=10)
    p1 = ticket_sla_pause_repository.create_pause(
        db_session,
        ticket_id=ticket.id,
        paused_at=t_pause_1,
        paused_by_user_id=fx["avail_agent_1"].id,
        created_at=t_pause_1,
    )
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, ticket.id) is not None

    # Duplicate open pause hits uq_ticket_active_sla_pause
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            ticket_sla_pause_repository.create_pause(
                db_session,
                ticket_id=ticket.id,
                paused_at=t_pause_1 + timedelta(minutes=1),
                paused_by_user_id=fx["avail_agent_1"].id,
            )

    # Reversed resumed_at < paused_at MUST raise ValueError (never silently clamp to 0)
    with pytest.raises(ValueError):
        ticket_sla_pause_repository.close_active_pause(
            db_session,
            ticket_id=ticket.id,
            resumed_at=t_pause_1 - timedelta(seconds=5),
            resumed_by_user_id=fx["cust_a"].id,
        )

    # Valid resume computes exact duration_seconds and frees active slot for second pause
    t_resume_1 = t_pause_1 + timedelta(minutes=3, seconds=15)
    closed_p1 = ticket_sla_pause_repository.close_active_pause(
        db_session,
        ticket_id=ticket.id,
        resumed_at=t_resume_1,
        resumed_by_user_id=fx["cust_a"].id,
    )
    assert closed_p1 is not None and closed_p1.id == p1.id
    assert closed_p1.duration_seconds == 195
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, ticket.id) is None

    t_pause_2 = t_resume_1 + timedelta(minutes=4)
    p2 = ticket_sla_pause_repository.create_pause(
        db_session,
        ticket_id=ticket.id,
        paused_at=t_pause_2,
        paused_by_user_id=fx["lead_active"].id,
        created_at=t_pause_2,
    )
    pauses = ticket_sla_pause_repository.list_for_ticket(db_session, ticket.id)
    assert [p.id for p in pauses] == [p1.id, p2.id]
    assert pauses[0].resumed_by_user is not None


def test_ticket_comment_status_history_and_notification_repositories(db_session: Session) -> None:
    """Verify comment SQL isolation & pagination, status history, and dedup notifications."""
    fx = _seed_ticket_repo_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(minutes=20)
    ticket = _create_sample_ticket_for_children(db_session, fx, t0)

    # 1. Comments: public vs internal isolation + chronological pagination
    c1 = ticket_comment_repository.create(
        db_session,
        ticket_id=ticket.id,
        author_id=fx["cust_a"].id,
        body="Public customer detail",
        is_internal=False,
        created_at=t0 + timedelta(minutes=1),
    )
    c2 = ticket_comment_repository.create(
        db_session,
        ticket_id=ticket.id,
        author_id=fx["avail_agent_1"].id,
        body="Secret internal agent note",
        is_internal=True,
        created_at=t0 + timedelta(minutes=2),
    )
    c3 = ticket_comment_repository.create(
        db_session,
        ticket_id=ticket.id,
        author_id=fx["avail_agent_1"].id,
        body="Public support reply",
        is_internal=False,
        created_at=t0 + timedelta(minutes=3),
    )

    pub_items, pub_total = ticket_comment_repository.list_for_ticket(
        db_session,
        ticket.id,
        include_internal=False,
    )
    assert pub_total == 2
    assert [c.id for c in pub_items] == [c1.id, c3.id]
    assert all(not c.is_internal for c in pub_items)

    all_items, all_total = ticket_comment_repository.list_for_ticket(
        db_session,
        ticket.id,
        include_internal=True,
        limit=2,
        offset=1,
    )
    assert all_total == 3
    assert [c.id for c in all_items] == [c2.id, c3.id]
    assert all_items[0].author.id == fx["avail_agent_1"].id

    for bad_limit in (0, 101):
        with pytest.raises(ValueError):
            ticket_comment_repository.list_for_ticket(
                db_session,
                ticket.id,
                include_internal=True,
                limit=bad_limit,
            )
    with pytest.raises(ValueError):
        ticket_comment_repository.list_for_ticket(
            db_session,
            ticket.id,
            include_internal=True,
            offset=-1,
        )

    # 2. Status history: valid enum preservation + chronological order
    h1 = ticket_status_history_repository.create(
        db_session,
        ticket_id=ticket.id,
        from_status=None,
        to_status=TicketStatus.NEW,
        changed_by_user_id=fx["cust_a"].id,
        change_source=StatusChangeSource.USER,
        created_at=t0,
    )
    h2 = ticket_status_history_repository.create(
        db_session,
        ticket_id=ticket.id,
        from_status=TicketStatus.NEW,
        to_status=TicketStatus.OPEN,
        changed_by_user_id=None,
        change_source=StatusChangeSource.SYSTEM_AUTO_ASSIGN,
        note="Round-robin assigned",
        created_at=t0 + timedelta(seconds=1),
    )
    history = ticket_status_history_repository.list_for_ticket(db_session, ticket.id)
    assert [h.id for h in history] == [h1.id, h2.id]
    assert history[0].from_status is None
    assert history[1].change_source == StatusChangeSource.SYSTEM_AUTO_ASSIGN.value

    with pytest.raises(ValueError):
        ticket_status_history_repository.create(
            db_session,
            ticket_id=ticket.id,
            from_status=TicketStatus.OPEN,
            to_status="InvalidStatus",
            changed_by_user_id=None,
            change_source=StatusChangeSource.USER,
        )

    # 3. Notifications: unread defaults & ON CONFLICT partial unique deduplication
    n1 = notification_repository.create(
        db_session,
        recipient_user_id=fx["lead_active"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.NEW_TICKET,
        title="New Ticket",
        message="Ticket raised",
        created_at=t0,
    )
    assert n1.is_read is False and n1.read_at is None

    dedup_key = f"sla_fr_breach:ticket:{ticket.id}:user:{fx['lead_active'].id}"
    inserted_first = notification_repository.create_deduplicated(
        db_session,
        recipient_user_id=fx["lead_active"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        title="First-Response SLA Breach",
        message="Breached",
        dedup_key=dedup_key,
        created_at=t0 + timedelta(hours=5),
    )
    assert inserted_first is True

    # Duplicate dedup_key returns False and MUST NOT abort surrounding transaction
    inserted_dup = notification_repository.create_deduplicated(
        db_session,
        recipient_user_id=fx["lead_active"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        title="First-Response SLA Breach Duplicate",
        message="Should be ignored",
        dedup_key=dedup_key,
        created_at=t0 + timedelta(hours=6),
    )
    assert inserted_dup is False

    # Confirm enclosing transaction remains healthy by creating another notification & querying
    n_after = notification_repository.create(
        db_session,
        recipient_user_id=fx["avail_agent_1"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.TICKET_ASSIGNED,
        title="Assigned",
        message="Assigned after duplicate dedup check",
        created_at=t0 + timedelta(hours=6),
    )
    assert n_after.id is not None
    dedup_count = db_session.scalar(
        select(func.count(Notification.id)).where(Notification.dedup_key == dedup_key)
    )
    assert dedup_count == 1

    with pytest.raises(ValueError):
        notification_repository.create_deduplicated(
            db_session,
            recipient_user_id=fx["lead_active"].id,
            ticket_id=ticket.id,
            event_type=NotificationEventType.NEW_TICKET,
            title="Bad",
            message="Blank dedup key",
            dedup_key="   ",
        )


def test_ticket_and_comment_request_schemas_validation_and_protected_fields() -> None:
    """Verify request trimming, protected/extra field rejection, and reopen version rules."""
    # 1. Strict Customer ticket creation forbids ownership & server-managed fields
    cust_ok = CustomerTicketCreateRequest(
        title="  VPN disconnects randomly  ",
        description="  Drops every 15 minutes on Windows 11.  ",
        category=TicketCategory.TECHNICAL,
        priority=TicketPriority.HIGH,
    )
    assert cust_ok.title == "VPN disconnects randomly"
    assert cust_ok.description == "Drops every 15 minutes on Windows 11."

    sla_escalation_ai_fields = (
        {"sla_policy_id": 1},
        {"first_response_due_at": datetime.now(UTC)},
        {"resolution_due_at": datetime.now(UTC)},
        {"sla_paused_at": datetime.now(UTC)},
        {"waiting_paused_seconds": 60},
        {"first_response_breached_at": datetime.now(UTC)},
        {"resolution_breached_at": datetime.now(UTC)},
        {"escalated_at": datetime.now(UTC)},
        {"first_response_breach_notified_at": datetime.now(UTC)},
        {"resolution_breach_notified_at": datetime.now(UTC)},
        {"ai_predicted_category": "Bug"},
        {"ai_predicted_priority": "Urgent"},
        {"ai_sentiment_label": "Angry"},
        {"is_urgent_or_angry": True},
        {"ai_category_reviewed": True},
        {"ai_priority_overridden": True},
    )

    for forbidden_field in (
        {"company_id": 1},
        {"contact_id": 1},
        {"created_by_user_id": 1},
        {"assigned_to_id": 2},
        {"status": "Closed"},
        {"version": 1},
        {"unexpected_key": "x"},
        *sla_escalation_ai_fields,
    ):
        with pytest.raises(ValidationError):
            CustomerTicketCreateRequest(
                title="Valid title",
                description="Valid description text.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
                **forbidden_field,
            )

    # 2. TicketCreateRequest still rejects creator/assignee/status/version/SLA/AI/extra keys
    for forbidden_create_field in (
        {"created_by_user_id": 1},
        {"assigned_to_id": 2},
        {"status": "Open"},
        {"version": 2},
        {"company_id": 0},
        {"contact_id": 0},
        {"unknown": 123},
        *sla_escalation_ai_fields,
    ):
        with pytest.raises(ValidationError):
            TicketCreateRequest(
                title="Valid title",
                description="Valid description text.",
                category=TicketCategory.BUG,
                priority=TicketPriority.URGENT,
                **forbidden_create_field,
            )

    # 3. TicketUpdateRequest requires strict int version >= 1, >= 1 mutable field, and rejects nulls/extras
    upd_ok = TicketUpdateRequest(version=1, title="  Updated Title  ", priority=TicketPriority.LOW)
    assert upd_ok.version == 1
    assert upd_ok.title == "Updated Title"

    for bad_update in (
        {"version": 1},
        {"version": 0, "title": "Updated"},
        {"version": 1, "title": None},
        {"version": 1, "description": None},
        {"version": 1, "category": None},
        {"version": 1, "priority": None},
        {"version": 1, "title": "Updated", "company_id": 2},
        {"title": "Missing version"},
        *({"version": 1, "title": "Updated", **f} for f in sla_escalation_ai_fields),
    ):
        with pytest.raises(ValidationError):
            TicketUpdateRequest(**bad_update)

    # 4. Status transition, manual assign, and reopen ALL require strict int version >= 1 & forbid extras
    tr_ok = TicketStatusTransitionRequest(version=2, status=TicketStatus.IN_PROGRESS, note="   ")
    assert tr_ok.version == 2
    assert tr_ok.note is None
    for bad_transition in (
        {"status": TicketStatus.OPEN},
        {"version": 2, "status": TicketStatus.OPEN, "from_status": TicketStatus.NEW},
        {"version": 2, "status": TicketStatus.OPEN, "unexpected": "x"},
    ):
        with pytest.raises(ValidationError):
            TicketStatusTransitionRequest(**bad_transition)

    assign_ok = TicketAssignRequest(version=3, assigned_to_id=5)
    assert assign_ok.version == 3
    assert assign_ok.assigned_to_id == 5
    for bad_assign in (
        {"assigned_to_id": 5},
        {"version": 1, "assigned_to_id": 0},
        {"version": 3, "assigned_to_id": 5, "assignment_type": "Manual"},
        {"version": 3, "assigned_to_id": 5, "assigned_by_user_id": 1},
        {"version": 3, "assigned_to_id": 5, "unexpected": "x"},
    ):
        with pytest.raises(ValidationError):
            TicketAssignRequest(**bad_assign)

    reopen_ok = TicketReopenRequest(version=4, reason="  Issue recurred today  ")
    assert reopen_ok.version == 4
    assert reopen_ok.reason == "Issue recurred today"
    reopen_blank = TicketReopenRequest(version=1, reason="   ")
    assert reopen_blank.reason is None
    for bad_reopen in (
        {},
        {"reason": "Missing version"},
        {"version": -1},
        {"version": 1, "extra": True},
    ):
        with pytest.raises(ValidationError):
            TicketReopenRequest(**bad_reopen)

    # Strict version validation across all versioned schemas: reject bool, float, str, 0; accept valid int
    for invalid_version in (True, False, 1.5, "1", 0):
        with pytest.raises(ValidationError):
            TicketUpdateRequest(version=invalid_version, title="Valid Title")
        with pytest.raises(ValidationError):
            TicketStatusTransitionRequest(version=invalid_version, status=TicketStatus.OPEN)
        with pytest.raises(ValidationError):
            TicketReopenRequest(version=invalid_version, reason="Reopening")
        with pytest.raises(ValidationError):
            TicketAssignRequest(version=invalid_version, assigned_to_id=5)

    # 5. Comment request privacy: Customer schema forbids is_internal & whitespace bodies
    c_cust = CustomerCommentCreateRequest(body="  Hello support  ")
    assert c_cust.body == "Hello support"
    with pytest.raises(ValidationError):
        CustomerCommentCreateRequest(body="   ")
    with pytest.raises(ValidationError):
        CustomerCommentCreateRequest(body="Note attempt", is_internal=True)

    c_staff = TicketCommentCreateRequest(body="  Internal log  ", is_internal=True)
    assert c_staff.is_internal is True
    with pytest.raises(ValidationError):
        TicketCommentCreateRequest(body="Bad", is_internal=False, ticket_id=1)


def test_role_separated_ticket_and_comment_response_serialization(db_session: Session) -> None:
    """Verify Customer schemas strip AI/sentiment/escalation fields and block internal notes."""
    fx = _seed_ticket_repo_fixtures(db_session)
    t0 = datetime.now(UTC) - timedelta(hours=3)
    ticket = _create_sample_ticket_for_children(db_session, fx, t0)

    # Populate internal company metadata + SLA/escalation/AI fields on ORM models
    fx["co_a"].domain = "alpha.example.com"
    fx["co_a"].notes = "Confidential internal account notes"

    # Populate internal SLA escalation/notification and AI/sentiment fields on Ticket ORM
    ticket.first_response_breached_at = t0 + timedelta(hours=1)
    ticket.resolution_breached_at = t0 + timedelta(hours=2)
    ticket.first_response_breach_notified_at = t0 + timedelta(hours=1, minutes=1)
    ticket.resolution_breach_notified_at = t0 + timedelta(hours=2, minutes=1)
    ticket.escalated_at = t0 + timedelta(hours=1, minutes=1)
    ticket.ai_predicted_category = TicketCategory.BILLING.value
    ticket.ai_predicted_priority = TicketPriority.URGENT.value
    ticket.ai_category_confidence = 0.87
    ticket.ai_priority_confidence = 0.92
    ticket.ai_classification_source = AiClassificationSource.ML_MODEL.value
    ticket.ai_sentiment_label = SentimentLabel.ANGRY.value
    ticket.ai_sentiment_score = -0.82
    ticket.is_urgent_or_angry = True
    ticket.ai_category_reviewed = True
    ticket.ai_priority_reviewed = False
    ticket.ai_category_overridden = True
    ticket.ai_priority_overridden = False
    db_session.flush()

    loaded_ticket = ticket_repository.get_by_id(
        db_session,
        ticket.id,
        with_relations=True,
        populate_existing=True,
    )
    assert loaded_ticket is not None

    staff_only_keys = {
        "sla_policy_id",
        "first_response_breached_at",
        "resolution_breached_at",
        "first_response_breach_notified_at",
        "resolution_breach_notified_at",
        "escalated_at",
        "ai_predicted_category",
        "ai_predicted_priority",
        "ai_category_confidence",
        "ai_priority_confidence",
        "ai_classification_source",
        "ai_sentiment_label",
        "ai_sentiment_score",
        "is_urgent_or_angry",
        "ai_category_reviewed",
        "ai_priority_reviewed",
        "ai_category_overridden",
        "ai_priority_overridden",
    }

    # Customer summary and Customer detail MUST omit staff-only keys and contact email
    cust_summary_dump = TicketSummaryResponse.model_validate(loaded_ticket).model_dump()
    assert staff_only_keys.isdisjoint(set(cust_summary_dump.keys()))
    assert cust_summary_dump["contact"] == {
        "id": loaded_ticket.contact.id,
        "full_name": loaded_ticket.contact.full_name,
    }
    assert "email" not in cust_summary_dump["contact"]
    assert cust_summary_dump["company"] == {
        "id": loaded_ticket.company.id,
        "name": loaded_ticket.company.name,
    }
    assert "notes" not in cust_summary_dump["company"]
    assert "domain" not in cust_summary_dump["company"]
    assert cust_summary_dump["assigned_to_user"] is not None
    assert "email" not in cust_summary_dump["assigned_to_user"]
    assert "password_hash" not in cust_summary_dump["assigned_to_user"]

    cust_detail_dump = TicketCustomerDetailResponse.model_validate(loaded_ticket).model_dump()
    assert staff_only_keys.isdisjoint(set(cust_detail_dump.keys()))
    assert cust_detail_dump["description"] == loaded_ticket.description
    assert "email" not in cust_detail_dump["contact"]
    assert "notes" not in cust_detail_dump["company"]
    assert "domain" not in cust_detail_dump["company"]
    assert "email" not in cust_detail_dump["assigned_to_user"]
    assert "password_hash" not in cust_detail_dump["assigned_to_user"]

    # Staff summary and Staff detail expose the authorized internal fields and contact email
    staff_summary = TicketStaffSummaryResponse.model_validate(loaded_ticket)
    assert isinstance(staff_summary.contact, TicketStaffContactSummary)
    assert staff_summary.contact.email == loaded_ticket.contact.email
    assert staff_summary.is_urgent_or_angry is True
    assert staff_summary.escalated_at == loaded_ticket.escalated_at
    assert staff_summary.first_response_breached_at == loaded_ticket.first_response_breached_at
    staff_summary_dump = staff_summary.model_dump()
    assert "notes" not in staff_summary_dump["company"]
    assert "domain" not in staff_summary_dump["company"]
    assert "email" not in staff_summary_dump["assigned_to_user"]
    assert "password_hash" not in staff_summary_dump["assigned_to_user"]

    staff_detail = TicketStaffDetailResponse.model_validate(loaded_ticket)
    assert isinstance(staff_detail.contact, TicketStaffContactSummary)
    assert staff_detail.contact.email == loaded_ticket.contact.email
    assert staff_detail.ai_predicted_category == TicketCategory.BILLING
    assert staff_detail.ai_sentiment_label == SentimentLabel.ANGRY
    assert staff_detail.first_response_breach_notified_at == loaded_ticket.first_response_breach_notified_at
    assert staff_detail.ai_category_overridden is True

    # Comments: PublicCommentResponse serializes public comments and REJECTS internal notes
    pub_comment = ticket_comment_repository.create(
        db_session,
        ticket_id=ticket.id,
        author_id=fx["avail_agent_1"].id,
        body="Public update",
        is_internal=False,
        created_at=t0,
    )
    priv_note = ticket_comment_repository.create(
        db_session,
        ticket_id=ticket.id,
        author_id=fx["avail_agent_1"].id,
        body="Internal investigation note",
        is_internal=True,
        created_at=t0 + timedelta(minutes=1),
    )

    pub_dto = PublicCommentResponse.model_validate(pub_comment)
    assert pub_dto.is_internal is False
    assert pub_dto.author is not None
    assert "password_hash" not in pub_dto.author.model_dump()
    assert "email" not in pub_dto.author.model_dump()

    with pytest.raises(ValidationError):
        PublicCommentResponse.model_validate(priv_note)

    staff_note_dto = TicketCommentResponse.model_validate(priv_note)
    assert staff_note_dto.is_internal is True
    assert staff_note_dto.body == "Internal investigation note"

    # History, assignment, and SLA pause response models serialize ORM rows cleanly
    hist = ticket_status_history_repository.create(
        db_session,
        ticket_id=ticket.id,
        from_status=TicketStatus.NEW,
        to_status=TicketStatus.OPEN,
        changed_by_user_id=None,
        change_source=StatusChangeSource.SYSTEM_AUTO_ASSIGN,
        created_at=t0,
    )
    assign = ticket_assignment_repository.create(
        db_session,
        ticket_id=ticket.id,
        assigned_to_id=fx["avail_agent_1"].id,
        assigned_by_user_id=None,
        assignment_type=AssignmentType.ROUND_ROBIN,
        assigned_at=t0,
    )
    pause = ticket_sla_pause_repository.create_pause(
        db_session,
        ticket_id=ticket.id,
        paused_at=t0,
        paused_by_user_id=fx["avail_agent_1"].id,
        created_at=t0,
    )
    hist_dto = TicketStatusHistoryResponse.model_validate(hist)
    assert hist_dto.to_status == TicketStatus.OPEN
    assign_dto = TicketAssignmentResponse.model_validate(assign)
    assert assign_dto.assignment_type == AssignmentType.ROUND_ROBIN
    assert assign_dto.assigned_to_user is not None
    assert "email" not in assign_dto.assigned_to_user.model_dump()
    assert "password_hash" not in assign_dto.assigned_to_user.model_dump()
    assert TicketSlaPauseResponse.model_validate(pause).paused_at == t0


