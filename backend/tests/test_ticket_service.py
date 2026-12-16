"""Service-layer tests for Stage 4.3 Checkpoint 2 (ticket_service & comment_service)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.security import hash_password
from app.models import (
    AssignmentType,
    Company,
    Notification,
    NotificationEventType,
    StatusChangeSource,
    TicketCategory,
    TicketComment,
    TicketPriority,
    TicketSlaPause,
    TicketStatus,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    round_robin_repository,
    ticket_assignment_repository,
    ticket_repository,
    ticket_sla_pause_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas.comment import CustomerCommentCreateRequest, TicketCommentCreateRequest
from app.schemas.ticket import (
    CustomerTicketCreateRequest,
    TicketCreateRequest,
    TicketReopenRequest,
    TicketStaffDetailResponse,
    TicketStaffSummaryResponse,
    TicketStatusTransitionRequest,
    TicketSummaryResponse,
    TicketCustomerDetailResponse,
    TicketUpdateRequest,
)
from app.services import comment_service, ticket_service


def _seed_service_fixtures(db: Session) -> dict:
    """Seed two companies, contacts, customers, agents, team leads, and admin."""
    co_a = Company(
        name="Svc Alpha Corp",
        domain="svcalpha.com",
        notes="Internal Alpha account notes",
        is_active=True,
    )
    co_b = Company(name="Svc Beta Corp", is_active=True)
    co_inactive = Company(name="Svc Inactive Corp", is_active=False)
    db.add_all([co_a, co_b, co_inactive])
    db.flush()

    pw = hash_password("TicketSvc!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Customer Alpha",
        email="cust-a@ticketsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=True,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="Customer Beta",
        email="cust-b@ticketsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=True,
        is_available_for_assignment=False,
    )
    cust_inactive_co = user_repository.create(
        db,
        company_id=co_inactive.id,
        full_name="Customer Inactive Co",
        email="cust-inactco@ticketsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=True,
        is_available_for_assignment=False,
    )
    cust_no_contact = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Customer Unlinked",
        email="cust-unlinked@ticketsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=True,
        is_available_for_assignment=False,
    )
    cust_inactive_user = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Customer Deactivated",
        email="cust-deact@ticketsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_active=False,
        is_available_for_assignment=False,
    )

    contact_a = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Alpha Contact",
        email="cust-a@ticketsvc.com",
        is_active=True,
    )
    contact_a_inactive = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=None,
        full_name="Alpha Inactive Contact",
        email="inactive-contact@ticketsvc.com",
        is_active=False,
    )
    contact_b = contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Beta Contact",
        email="cust-b@ticketsvc.com",
        is_active=True,
    )
    contact_inactive_co = contact_repository.create(
        db,
        company_id=co_inactive.id,
        user_id=cust_inactive_co.id,
        full_name="Inactive Co Contact",
        email="cust-inactco@ticketsvc.com",
        is_active=True,
    )

    agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="Svc Agent 1",
        email="agent1@ticketsvc.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_2 = user_repository.create(
        db,
        company_id=None,
        full_name="Svc Agent 2",
        email="agent2@ticketsvc.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Svc Lead",
        email="lead@ticketsvc.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Svc Admin",
        email="admin@ticketsvc.com",
        password_hash=pw,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    state = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(
        db, state, None, updated_at=datetime.now(UTC)
    )
    db.commit()

    return {
        "co_a": co_a,
        "co_b": co_b,
        "co_inactive": co_inactive,
        "cust_a": cust_a,
        "cust_b": cust_b,
        "cust_inactive_co": cust_inactive_co,
        "cust_no_contact": cust_no_contact,
        "cust_inactive_user": cust_inactive_user,
        "contact_a": contact_a,
        "contact_a_inactive": contact_a_inactive,
        "contact_b": contact_b,
        "contact_inactive_co": contact_inactive_co,
        "agent_1": agent_1,
        "agent_2": agent_2,
        "lead": lead,
        "admin": admin,
    }


def test_ticket_creation_permissions_company_contact_validation_and_round_robin(
    db_session: Session,
) -> None:
    """Verify Customer/Staff create rules, company/contact checks, round-robin, and notifications."""
    fx = _seed_service_fixtures(db_session)

    # 1. Customer creates ticket -> company/contact derived, round-robin assigns agent_1 -> Open
    created_cust = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Cannot connect to VPN",
            description="VPN client fails handshake with error 720.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.HIGH,
        ),
        acting_user=fx["cust_a"],
    )
    assert isinstance(created_cust, TicketCustomerDetailResponse)
    assert created_cust.company_id == fx["co_a"].id
    assert created_cust.contact_id == fx["contact_a"].id
    assert created_cust.created_by_user_id == fx["cust_a"].id
    assert created_cust.assigned_to_id == fx["agent_1"].id
    assert created_cust.status == TicketStatus.OPEN
    assert created_cust.version == 1
    assert "email" not in created_cust.model_dump()["contact"]

    # History has initial None->New (USER) and New->Open (SYSTEM_AUTO_ASSIGN)
    history = ticket_status_history_repository.list_for_ticket(
        db_session, created_cust.id
    )
    assert [(h.from_status, h.to_status, h.change_source) for h in history] == [
        (None, TicketStatus.NEW.value, StatusChangeSource.USER.value),
        (
            TicketStatus.NEW.value,
            TicketStatus.OPEN.value,
            StatusChangeSource.SYSTEM_AUTO_ASSIGN.value,
        ),
    ]

    # Notifications: NEW_TICKET -> Team Lead, TICKET_ASSIGNED -> agent_1
    notifs = list(
        db_session.scalars(
            select(Notification).where(Notification.ticket_id == created_cust.id)
        ).all()
    )
    assert {
        (n.event_type, n.recipient_user_id) for n in notifs
    } == {
        (NotificationEventType.NEW_TICKET.value, fx["lead"].id),
        (NotificationEventType.TICKET_ASSIGNED.value, fx["agent_1"].id),
    }

    # Customer cannot bypass with TicketCreateRequest company_id/contact_id
    with pytest.raises(ForbiddenError):
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Override attempt",
                description="Trying to target company B.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
                company_id=fx["co_b"].id,
                contact_id=fx["contact_b"].id,
            ),
            acting_user=fx["cust_a"],
        )

    # Inactive user, inactive company, unlinked customer, inactive contact rejections
    with pytest.raises(ForbiddenError) as exc_inact_user:
        ticket_service.create_ticket(
            db_session,
            CustomerTicketCreateRequest(
                title="Blocked",
                description="Deactivated customer.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
            ),
            acting_user=fx["cust_inactive_user"],
        )
    assert exc_inact_user.value.code == "INACTIVE_USER"

    with pytest.raises(ForbiddenError) as exc_inact_co:
        ticket_service.create_ticket(
            db_session,
            CustomerTicketCreateRequest(
                title="Inactive co",
                description="Company disabled.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
            ),
            acting_user=fx["cust_inactive_co"],
        )
    assert exc_inact_co.value.code == "INACTIVE_COMPANY"

    with pytest.raises(BusinessRuleError) as exc_unlinked:
        ticket_service.create_ticket(
            db_session,
            CustomerTicketCreateRequest(
                title="No contact",
                description="Customer lacks linked CRM contact.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
            ),
            acting_user=fx["cust_no_contact"],
        )
    assert exc_unlinked.value.code == "CONTACT_NOT_LINKED"

    # Support Agent cannot create tickets
    with pytest.raises(ForbiddenError):
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Agent attempt",
                description="Agents cannot create tickets.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
                contact_id=fx["contact_a"].id,
            ),
            acting_user=fx["agent_1"],
        )

    # 2. Staff-assisted creation: requires contact_id, derives/verifies company_id
    with pytest.raises(BusinessRuleError) as exc_req_contact:
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Missing contact",
                description="Staff forgot contact_id.",
                category=TicketCategory.BILLING,
                priority=TicketPriority.MEDIUM,
            ),
            acting_user=fx["lead"],
        )
    assert exc_req_contact.value.code == "CONTACT_REQUIRED"

    with pytest.raises(BusinessRuleError) as exc_mismatch:
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Mismatch",
                description="Contact B with Company A.",
                category=TicketCategory.BILLING,
                priority=TicketPriority.MEDIUM,
                company_id=fx["co_a"].id,
                contact_id=fx["contact_b"].id,
            ),
            acting_user=fx["admin"],
        )
    assert exc_mismatch.value.code == "COMPANY_CONTACT_MISMATCH"

    with pytest.raises(BusinessRuleError) as exc_inact_ct:
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Inactive contact",
                description="Inactive CRM contact.",
                category=TicketCategory.BILLING,
                priority=TicketPriority.MEDIUM,
                contact_id=fx["contact_a_inactive"].id,
            ),
            acting_user=fx["lead"],
        )
    assert exc_inact_ct.value.code == "INACTIVE_CONTACT"

    with pytest.raises(BusinessRuleError) as exc_staff_inact_co:
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Inactive company contact",
                description="Belongs to inactive company.",
                category=TicketCategory.BILLING,
                priority=TicketPriority.MEDIUM,
                contact_id=fx["contact_inactive_co"].id,
            ),
            acting_user=fx["admin"],
        )
    assert exc_staff_inact_co.value.code == "INACTIVE_COMPANY"

    with pytest.raises(NotFoundError):
        ticket_service.create_ticket(
            db_session,
            TicketCreateRequest(
                title="Missing contact",
                description="Nonexistent contact ID.",
                category=TicketCategory.BILLING,
                priority=TicketPriority.MEDIUM,
                contact_id=99999999,
            ),
            acting_user=fx["admin"],
        )

    # Valid staff creation omitting company_id -> derives company from contact & assigns agent_2
    created_staff = ticket_service.create_ticket(
        db_session,
        TicketCreateRequest(
            title="Staff-assisted invoice question",
            description="Customer called regarding Q4 invoice discrepancy.",
            category=TicketCategory.BILLING,
            priority=TicketPriority.URGENT,
            contact_id=fx["contact_b"].id,
        ),
        acting_user=fx["lead"],
    )
    assert isinstance(created_staff, TicketStaffDetailResponse)
    assert created_staff.company_id == fx["co_b"].id
    assert created_staff.assigned_to_id == fx["agent_2"].id
    assert created_staff.contact is not None
    assert created_staff.contact.email == fx["contact_b"].email


def test_ticket_listing_and_detail_isolation_and_lazy_auto_close(
    db_session: Session,
) -> None:
    """Verify role-scoped listing, cross-company/agent blocks, and lazy 7-day auto-close."""
    fx = _seed_service_fixtures(db_session)

    # Create one ticket for Alpha (assigned to agent_1) and one for Beta (assigned to agent_2)
    t_a = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Alpha Ticket",
            description="Alpha portal issue.",
            category=TicketCategory.BUG,
            priority=TicketPriority.HIGH,
        ),
        acting_user=fx["cust_a"],
    )
    t_b = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Beta Ticket",
            description="Beta portal issue.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.LOW,
        ),
        acting_user=fx["cust_b"],
    )

    # Customer A sees only Alpha tickets as TicketSummaryResponse
    cust_a_list = ticket_service.list_tickets(db_session, acting_user=fx["cust_a"])
    assert cust_a_list.total == 1
    assert isinstance(cust_a_list.items[0], TicketSummaryResponse)
    assert cust_a_list.items[0].id == t_a.id
    assert "email" not in cust_a_list.items[0].model_dump()["contact"]

    # Customer A blocked from Company B filter, internal filters, or Company B detail
    for kwargs in (
        {"company_id": fx["co_b"].id},
        {"sla_breached": True},
        {"is_urgent_or_angry": True},
        {"unassigned_only": True},
        {"assigned_to_id": fx["agent_1"].id},
    ):
        with pytest.raises(ForbiddenError):
            ticket_service.list_tickets(db_session, acting_user=fx["cust_a"], **kwargs)

    with pytest.raises(ForbiddenError):
        ticket_service.get_ticket_detail(db_session, t_b.id, acting_user=fx["cust_a"])

    # Agent 1 sees only Agent 1's assigned tickets and cannot view Agent 2's ticket
    agent1_list = ticket_service.list_tickets(db_session, acting_user=fx["agent_1"])
    assert [item.id for item in agent1_list.items] == [t_a.id]
    assert isinstance(agent1_list.items[0], TicketStaffSummaryResponse)

    with pytest.raises(ForbiddenError):
        ticket_service.list_tickets(
            db_session, acting_user=fx["agent_1"], unassigned_only=True
        )
    with pytest.raises(ForbiddenError):
        ticket_service.get_ticket_detail(db_session, t_b.id, acting_user=fx["agent_1"])

    # Team Lead sees both tickets across companies
    lead_list = ticket_service.list_tickets(db_session, acting_user=fx["lead"])
    assert lead_list.total == 2

    # Backdate t_a to Resolved 8 days ago -> lazy auto-close triggers on detail read
    orm_ta = ticket_repository.get_by_id(db_session, t_a.id, populate_existing=True)
    assert orm_ta is not None
    resolved_8d_ago = datetime.now(UTC) - timedelta(days=8)
    orm_ta.status = TicketStatus.RESOLVED.value
    orm_ta.resolved_at = resolved_8d_ago
    db_session.commit()

    detail_after_read = ticket_service.get_ticket_detail(
        db_session, t_a.id, acting_user=fx["cust_a"]
    )
    assert detail_after_read.status == TicketStatus.CLOSED
    assert detail_after_read.resolved_at == resolved_8d_ago
    assert detail_after_read.closed_at is not None
    assert detail_after_read.version == 2

    hist = ticket_status_history_repository.list_for_ticket(db_session, t_a.id)
    assert hist[-1].from_status == TicketStatus.RESOLVED.value
    assert hist[-1].to_status == TicketStatus.CLOSED.value
    assert hist[-1].change_source == StatusChangeSource.SYSTEM_AUTO_CLOSE.value
    assert hist[-1].changed_by_user_id is None


def test_ticket_update_optimistic_concurrency_and_priority_sla_recalc(
    db_session: Session,
) -> None:
    """Verify PATCH RBAC, stale version 409, AI review flags, priority SLA recalc, and Closed block."""
    fx = _seed_service_fixtures(db_session)
    ticket_dto = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Slow dashboard load",
            description="Takes 20s to render charts.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.LOW,
        ),
        acting_user=fx["cust_a"],
    )
    # Seed AI prediction to verify review/override flags on edit
    orm_ticket = ticket_repository.get_by_id(db_session, ticket_dto.id, populate_existing=True)
    assert orm_ticket is not None
    orm_ticket.ai_predicted_category = TicketCategory.BUG.value
    orm_ticket.ai_predicted_priority = TicketPriority.HIGH.value
    db_session.commit()

    # Customer and unassigned Support Agent (agent_2) cannot PATCH ticket attributes
    with pytest.raises(ForbiddenError):
        ticket_service.update_ticket(
            db_session,
            ticket_dto.id,
            TicketUpdateRequest(version=1, title="Customer edit"),
            acting_user=fx["cust_a"],
        )
    with pytest.raises(ForbiddenError):
        ticket_service.update_ticket(
            db_session,
            ticket_dto.id,
            TicketUpdateRequest(version=1, title="Other agent edit"),
            acting_user=fx["agent_2"],
        )

    # Assigned Support Agent updates category (matches AI -> not overridden) and priority (differs -> overridden)
    updated = ticket_service.update_ticket(
        db_session,
        ticket_dto.id,
        TicketUpdateRequest(
            version=1,
            title="Very slow dashboard load",
            category=TicketCategory.BUG,
            priority=TicketPriority.URGENT,
        ),
        acting_user=fx["agent_1"],
    )
    assert updated.version == 2
    assert updated.title == "Very slow dashboard load"
    assert updated.category == TicketCategory.BUG
    assert updated.priority == TicketPriority.URGENT
    assert updated.ai_category_reviewed is True
    assert updated.ai_category_overridden is False
    assert updated.ai_priority_reviewed is True
    assert updated.ai_priority_overridden is True
    assert updated.first_response_target_minutes == 60
    assert updated.resolution_target_minutes == 240
    assert updated.first_response_due_at == orm_ticket.sla_started_at + timedelta(minutes=60)

    # Stale version=1 raises 409 STALE_VERSION without modifying DB
    with pytest.raises(ConflictError) as exc_stale:
        ticket_service.update_ticket(
            db_session,
            ticket_dto.id,
            TicketUpdateRequest(version=1, title="Stale overwrite"),
            acting_user=fx["lead"],
        )
    assert exc_stale.value.code == "STALE_VERSION"

    # Closing ticket blocks future updates with 422 TICKET_CLOSED
    ticket_service.transition_ticket_status(
        db_session,
        ticket_dto.id,
        TicketStatusTransitionRequest(version=2, status=TicketStatus.RESOLVED),
        acting_user=fx["agent_1"],
    )
    ticket_service.transition_ticket_status(
        db_session,
        ticket_dto.id,
        TicketStatusTransitionRequest(version=3, status=TicketStatus.CLOSED),
        acting_user=fx["lead"],
    )
    with pytest.raises(BusinessRuleError) as exc_closed:
        ticket_service.update_ticket(
            db_session,
            ticket_dto.id,
            TicketUpdateRequest(version=4, title="Edit closed"),
            acting_user=fx["admin"],
        )
    assert exc_closed.value.code == "TICKET_CLOSED"


def test_ticket_status_transitions_sla_pauses_and_seven_day_reopen(
    db_session: Session,
) -> None:
    """Verify transition matrix, unassigned New->Open block, SLA pauses, 7d reopen, and auto-close."""
    fx = _seed_service_fixtures(db_session)

    # 1. Create unassigned New ticket by temporarily disabling round-robin eligibility
    fx["agent_1"].is_available_for_assignment = False
    fx["agent_2"].is_available_for_assignment = False
    db_session.commit()

    new_unassigned = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Unassigned ticket",
            description="No agents currently available.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.MEDIUM,
        ),
        acting_user=fx["cust_a"],
    )
    assert new_unassigned.status == TicketStatus.NEW
    assert new_unassigned.assigned_to_id is None

    # Direct New -> Open without assignee must fail with ASSIGNMENT_REQUIRED
    with pytest.raises(BusinessRuleError) as exc_assign_req:
        ticket_service.transition_ticket_status(
            db_session,
            new_unassigned.id,
            TicketStatusTransitionRequest(version=1, status=TicketStatus.OPEN),
            acting_user=fx["lead"],
        )
    assert exc_assign_req.value.code == "ASSIGNMENT_REQUIRED"

    # Also test reopening an unassigned Resolved ticket:
    # (a) When no agent is eligible -> stays unassigned
    orm_unassigned = ticket_repository.get_by_id(
        db_session, new_unassigned.id, populate_existing=True
    )
    assert orm_unassigned is not None
    orm_unassigned.status = TicketStatus.RESOLVED.value
    orm_unassigned.resolved_at = datetime.now(UTC) - timedelta(hours=2)
    db_session.commit()

    reopened_still_unassigned = ticket_service.reopen_ticket(
        db_session,
        new_unassigned.id,
        TicketReopenRequest(version=1, reason="Still occurring"),
        acting_user=fx["cust_a"],
    )
    assert reopened_still_unassigned.status == TicketStatus.OPEN
    assert reopened_still_unassigned.assigned_to_id is None
    assert reopened_still_unassigned.version == 2

    # (b) Re-enable agent_1, resolve again, reopen unassigned -> round-robin assigns agent_1!
    fx["agent_1"].is_available_for_assignment = True
    orm_unassigned = ticket_repository.get_by_id(
        db_session, new_unassigned.id, populate_existing=True
    )
    assert orm_unassigned is not None
    orm_unassigned.status = TicketStatus.RESOLVED.value
    orm_unassigned.resolved_at = datetime.now(UTC) - timedelta(hours=1)
    db_session.commit()

    reopened_auto_assigned = ticket_service.reopen_ticket(
        db_session,
        new_unassigned.id,
        TicketReopenRequest(version=2, reason="Reopen with agent pool active"),
        acting_user=fx["cust_a"],
    )
    assert reopened_auto_assigned.status == TicketStatus.OPEN
    assert reopened_auto_assigned.assigned_to_id == fx["agent_1"].id
    assert reopened_auto_assigned.version == 3
    assigns = ticket_assignment_repository.list_for_ticket(db_session, new_unassigned.id)
    assert len(assigns) == 1
    assert assigns[0].assignment_type == AssignmentType.ROUND_ROBIN.value

    # 2. Normal lifecycle transitions + pause/resume + invalid transition rejections
    t_dto = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Lifecycle workflow ticket",
            description="Testing state transitions and pauses.",
            category=TicketCategory.BUG,
            priority=TicketPriority.HIGH,
        ),
        acting_user=fx["cust_a"],
    )
    # Customer cannot call transition_ticket_status
    with pytest.raises(ForbiddenError):
        ticket_service.transition_ticket_status(
            db_session,
            t_dto.id,
            TicketStatusTransitionRequest(version=1, status=TicketStatus.IN_PROGRESS),
            acting_user=fx["cust_a"],
        )

    # Open -> Closed invalid directly; Open -> Open same-status invalid
    for invalid_target in (TicketStatus.CLOSED, TicketStatus.OPEN, TicketStatus.NEW):
        with pytest.raises(BusinessRuleError) as exc_inv:
            ticket_service.transition_ticket_status(
                db_session,
                t_dto.id,
                TicketStatusTransitionRequest(version=1, status=invalid_target),
                acting_user=fx["agent_1"],
            )
        assert exc_inv.value.code == "INVALID_STATUS_TRANSITION"

    # Open -> In Progress -> Waiting on Customer (creates pause) -> In Progress (closes pause) -> Resolved
    s2 = ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=1, status=TicketStatus.IN_PROGRESS),
        acting_user=fx["agent_1"],
    )
    assert s2.version == 2

    s3 = ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=2, status=TicketStatus.WAITING_ON_CUSTOMER),
        acting_user=fx["agent_1"],
    )
    assert s3.version == 3
    assert s3.sla_paused_at is not None
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, t_dto.id) is not None

    s4 = ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=3, status=TicketStatus.IN_PROGRESS),
        acting_user=fx["agent_1"],
    )
    assert s4.version == 4
    assert s4.sla_paused_at is None
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, t_dto.id) is None

    s5 = ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=4, status=TicketStatus.RESOLVED),
        acting_user=fx["agent_1"],
    )
    assert s5.version == 5
    assert s5.resolved_at is not None

    # 3. Expired Resolved (> 7 days) reopen attempt persists auto-close AND returns 422 REOPEN_WINDOW_EXPIRED
    orm_t = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert orm_t is not None
    orm_t.resolved_at = datetime.now(UTC) - timedelta(days=7, minutes=1)
    db_session.commit()

    with pytest.raises(BusinessRuleError) as exc_expired:
        ticket_service.reopen_ticket(
            db_session,
            t_dto.id,
            TicketReopenRequest(version=5, reason="Too late"),
            acting_user=fx["cust_a"],
        )
    assert exc_expired.value.code == "REOPEN_WINDOW_EXPIRED"

    persisted_closed = ticket_repository.get_by_id(
        db_session, t_dto.id, populate_existing=True
    )
    assert persisted_closed is not None
    assert persisted_closed.status == TicketStatus.CLOSED.value
    assert persisted_closed.closed_at is not None
    assert persisted_closed.version == 6

    # 4. auto_close_if_expired refuses to commit unrelated pending changes
    unexpired_t = ticket_repository.get_by_id(
        db_session, new_unassigned.id, populate_existing=True
    )
    assert unexpired_t is not None
    unexpired_t.status = TicketStatus.RESOLVED.value
    unexpired_t.resolved_at = datetime.now(UTC) - timedelta(days=9)
    db_session.commit()

    locked_expired = ticket_repository.get_by_id_for_update(db_session, unexpired_t.id)
    assert locked_expired is not None
    dirty_company = Company(name="Unrelated Pending Co", is_active=True)
    db_session.add(dirty_company)
    with pytest.raises(RuntimeError, match="clean transaction"):
        ticket_service.auto_close_if_expired(
            db_session, locked_expired, now=datetime.now(UTC)
        )
    db_session.rollback()


def test_transition_update_comment_auto_close_boundaries_and_edge_cases(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify auto-close via transition/update/comment, stale versions, pause->Resolved, and 7d edge."""
    fx = _seed_service_fixtures(db_session)

    # Helper to create and move a ticket to Resolved cleanly
    def _create_resolved_ticket(title: str) -> tuple[int, int]:
        dto = ticket_service.create_ticket(
            db_session,
            CustomerTicketCreateRequest(
                title=title,
                description="Regression edge-case ticket.",
                category=TicketCategory.TECHNICAL,
                priority=TicketPriority.HIGH,
            ),
            acting_user=fx["cust_a"],
        )
        res_dto = ticket_service.transition_ticket_status(
            db_session,
            dto.id,
            TicketStatusTransitionRequest(version=1, status=TicketStatus.RESOLVED),
            acting_user=fx["lead"],
        )
        return res_dto.id, res_dto.version

    # 1. Expired Resolved ticket auto-close via transition_ticket_status, update_ticket, and add_comment
    t_trans_id, t_trans_ver = _create_resolved_ticket("Expired for transition")
    t_upd_id, t_upd_ver = _create_resolved_ticket("Expired for update")
    t_cmt_id, t_cmt_ver = _create_resolved_ticket("Expired for comment")
    expired_resolved_at = datetime.now(UTC) - timedelta(days=8)
    for tid in (t_trans_id, t_upd_id, t_cmt_id):
        orm_row = ticket_repository.get_by_id(db_session, tid, populate_existing=True)
        assert orm_row is not None
        orm_row.resolved_at = expired_resolved_at
    db_session.commit()

    with pytest.raises(BusinessRuleError) as exc_tr_closed:
        ticket_service.transition_ticket_status(
            db_session,
            t_trans_id,
            TicketStatusTransitionRequest(version=t_trans_ver, status=TicketStatus.CLOSED),
            acting_user=fx["lead"],
        )
    assert exc_tr_closed.value.code == "TICKET_CLOSED"
    closed_tr = ticket_repository.get_by_id(db_session, t_trans_id, populate_existing=True)
    assert closed_tr is not None
    assert closed_tr.status == TicketStatus.CLOSED.value
    assert closed_tr.version == t_trans_ver + 1

    with pytest.raises(BusinessRuleError) as exc_upd_closed:
        ticket_service.update_ticket(
            db_session,
            t_upd_id,
            TicketUpdateRequest(version=t_upd_ver, title="Expired edit"),
            acting_user=fx["lead"],
        )
    assert exc_upd_closed.value.code == "TICKET_CLOSED"
    closed_upd = ticket_repository.get_by_id(db_session, t_upd_id, populate_existing=True)
    assert closed_upd is not None
    assert closed_upd.status == TicketStatus.CLOSED.value
    assert closed_upd.version == t_upd_ver + 1

    with pytest.raises(BusinessRuleError) as exc_cmt_closed:
        comment_service.add_comment(
            db_session,
            t_cmt_id,
            CustomerCommentCreateRequest(body="Expired reply"),
            acting_user=fx["cust_a"],
        )
    assert exc_cmt_closed.value.code == "TICKET_CLOSED"
    closed_cmt = ticket_repository.get_by_id(db_session, t_cmt_id, populate_existing=True)
    assert closed_cmt is not None
    assert closed_cmt.status == TicketStatus.CLOSED.value
    assert closed_cmt.version == t_cmt_ver + 1

    # 2. Stale-version 409 errors on transition_ticket_status and reopen_ticket
    t_occ = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Stale version lifecycle checks",
            description="Verify 409 on transition and reopen.",
            category=TicketCategory.BUG,
            priority=TicketPriority.MEDIUM,
        ),
        acting_user=fx["cust_a"],
    )
    occ_agent = (
        fx["agent_1"] if t_occ.assigned_to_id == fx["agent_1"].id else fx["agent_2"]
    )
    # 3 & 4. Open -> In Progress -> Open -> In Progress -> Waiting on Customer -> Resolved (direct)
    s_ip = ticket_service.transition_ticket_status(
        db_session,
        t_occ.id,
        TicketStatusTransitionRequest(version=1, status=TicketStatus.IN_PROGRESS),
        acting_user=occ_agent,
    )
    assert s_ip.version == 2

    with pytest.raises(ConflictError) as exc_stale_tr:
        ticket_service.transition_ticket_status(
            db_session,
            t_occ.id,
            TicketStatusTransitionRequest(version=1, status=TicketStatus.WAITING_ON_CUSTOMER),
            acting_user=occ_agent,
        )
    assert exc_stale_tr.value.code == "STALE_VERSION"

    s_back_open = ticket_service.transition_ticket_status(
        db_session,
        t_occ.id,
        TicketStatusTransitionRequest(version=2, status=TicketStatus.OPEN),
        acting_user=occ_agent,
    )
    assert s_back_open.status == TicketStatus.OPEN
    assert s_back_open.version == 3

    s_ip2 = ticket_service.transition_ticket_status(
        db_session,
        t_occ.id,
        TicketStatusTransitionRequest(version=3, status=TicketStatus.IN_PROGRESS),
        acting_user=occ_agent,
    )
    s_wait = ticket_service.transition_ticket_status(
        db_session,
        t_occ.id,
        TicketStatusTransitionRequest(version=s_ip2.version, status=TicketStatus.WAITING_ON_CUSTOMER),
        acting_user=occ_agent,
    )
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, t_occ.id) is not None

    s_res_from_wait = ticket_service.transition_ticket_status(
        db_session,
        t_occ.id,
        TicketStatusTransitionRequest(version=s_wait.version, status=TicketStatus.RESOLVED),
        acting_user=occ_agent,
    )
    assert s_res_from_wait.status == TicketStatus.RESOLVED
    assert s_res_from_wait.sla_paused_at is None
    assert s_res_from_wait.resolved_at is not None
    assert ticket_sla_pause_repository.get_active_for_ticket(db_session, t_occ.id) is None
    pauses = ticket_sla_pause_repository.list_for_ticket(db_session, t_occ.id)
    assert len(pauses) == 1 and pauses[0].resumed_at is not None

    # Stale version on reopen_ticket
    with pytest.raises(ConflictError) as exc_stale_reopen:
        ticket_service.reopen_ticket(
            db_session,
            t_occ.id,
            TicketReopenRequest(version=s_res_from_wait.version - 1, reason="Stale reopen"),
            acting_user=fx["cust_a"],
        )
    assert exc_stale_reopen.value.code == "STALE_VERSION"

    # 5. Exact 7-day reopen boundary: now == resolved_at + timedelta(days=7) must be ALLOWED
    exact_boundary_now = s_res_from_wait.resolved_at + timedelta(days=7)
    monkeypatch.setattr("app.services.sla_service.utc_now", lambda: exact_boundary_now)
    reopened_at_boundary = ticket_service.reopen_ticket(
        db_session,
        t_occ.id,
        TicketReopenRequest(version=s_res_from_wait.version, reason="Exact 7-day mark"),
        acting_user=fx["cust_a"],
    )
    assert reopened_at_boundary.status == TicketStatus.OPEN
    assert reopened_at_boundary.version == s_res_from_wait.version + 1
    monkeypatch.undo()

    # 6 & 7. Staff public + internal comments on Resolved ticket & second public reply FR SLA preservation
    t_cmt_edge = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="First response and Resolved staff comments",
            description="Check second public reply and Resolved staff comments.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.MEDIUM,
        ),
        acting_user=fx["cust_a"],
    )
    fr_agent = (
        fx["agent_1"]
        if t_cmt_edge.assigned_to_id == fx["agent_1"].id
        else fx["agent_2"]
    )
    comment_service.add_comment(
        db_session,
        t_cmt_edge.id,
        TicketCommentCreateRequest(body="First public staff response", is_internal=False),
        acting_user=fr_agent,
    )
    after_first = ticket_repository.get_by_id(
        db_session, t_cmt_edge.id, populate_existing=True
    )
    assert after_first is not None
    original_fr_at = after_first.first_responded_at
    assert original_fr_at is not None
    assert after_first.version == 2

    # Second staff public reply leaves first_responded_at and version unchanged
    comment_service.add_comment(
        db_session,
        t_cmt_edge.id,
        TicketCommentCreateRequest(body="Second public staff follow-up", is_internal=False),
        acting_user=fr_agent,
    )
    after_second = ticket_repository.get_by_id(
        db_session, t_cmt_edge.id, populate_existing=True
    )
    assert after_second is not None
    assert after_second.first_responded_at == original_fr_at
    assert after_second.version == 2

    # Resolve ticket -> Staff can still post both public comment and internal note on Resolved ticket
    res_cmt_edge = ticket_service.transition_ticket_status(
        db_session,
        t_cmt_edge.id,
        TicketStatusTransitionRequest(version=2, status=TicketStatus.RESOLVED),
        acting_user=fr_agent,
    )
    staff_pub_on_resolved = comment_service.add_comment(
        db_session,
        t_cmt_edge.id,
        TicketCommentCreateRequest(body="Public closing summary", is_internal=False),
        acting_user=fr_agent,
    )
    staff_note_on_resolved = comment_service.add_comment(
        db_session,
        t_cmt_edge.id,
        TicketCommentCreateRequest(body="Internal QA note post-resolution", is_internal=True),
        acting_user=fx["lead"],
    )
    assert staff_pub_on_resolved.is_internal is False
    assert staff_note_on_resolved.is_internal is True
    assert (
        ticket_repository.get_by_id(
            db_session, t_cmt_edge.id, populate_existing=True
        ).status
        == res_cmt_edge.status.value
    )


def test_comment_service_privacy_customer_reply_and_first_response_sla(
    db_session: Session,
) -> None:
    """Verify internal note isolation, Customer Waiting reply transition, Resolved block, and FR SLA."""
    fx = _seed_service_fixtures(db_session)

    t_dto = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="Need billing clarification",
            description="Please explain charge #991.",
            category=TicketCategory.BILLING,
            priority=TicketPriority.HIGH,
        ),
        acting_user=fx["cust_a"],
    )

    # Customer cannot post internal notes
    with pytest.raises(ForbiddenError):
        comment_service.add_comment(
            db_session,
            t_dto.id,
            TicketCommentCreateRequest(body="Internal hack", is_internal=True),
            acting_user=fx["cust_a"],
        )

    # Unassigned Support Agent and cross-company Customer cannot comment or list
    with pytest.raises(ForbiddenError):
        comment_service.add_comment(
            db_session,
            t_dto.id,
            TicketCommentCreateRequest(body="Unauthorized agent", is_internal=False),
            acting_user=fx["agent_2"],
        )
    with pytest.raises(ForbiddenError):
        comment_service.list_comments(db_session, t_dto.id, acting_user=fx["cust_b"])

    # 1. Assigned agent posts private internal note -> does NOT set first_responded_at or bump version
    note_dto = comment_service.add_comment(
        db_session,
        t_dto.id,
        TicketCommentCreateRequest(body="Checking Stripe ledger internally.", is_internal=True),
        acting_user=fx["agent_1"],
    )
    assert note_dto.is_internal is True

    after_note = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert after_note is not None
    assert after_note.first_responded_at is None
    assert after_note.version == 1

    # Customer list_comments excludes internal note; Staff sees it
    assert comment_service.list_comments(db_session, t_dto.id, acting_user=fx["cust_a"]).total == 0
    assert comment_service.list_comments(db_session, t_dto.id, acting_user=fx["agent_1"]).total == 1

    # 2. Assigned agent posts first PUBLIC reply -> sets first_responded_at, bumps version, notifies Customer
    pub_staff_dto = comment_service.add_comment(
        db_session,
        t_dto.id,
        TicketCommentCreateRequest(body="That charge is your annual seat renewal.", is_internal=False),
        acting_user=fx["agent_1"],
    )
    assert pub_staff_dto.is_internal is False

    after_pub = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert after_pub is not None
    assert after_pub.first_responded_at is not None
    assert after_pub.version == 2

    cust_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == t_dto.id,
                Notification.recipient_user_id == fx["cust_a"].id,
                Notification.event_type == NotificationEventType.TICKET_REPLY.value,
            )
        ).all()
    )
    assert len(cust_notifs) == 1

    # 3. Move to Waiting on Customer (backdating pause start 10s so delta >= 1s), then Customer replies
    t_wait = ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=2, status=TicketStatus.WAITING_ON_CUSTOMER),
        acting_user=fx["agent_1"],
    )
    assert t_wait.version == 3
    pause = ticket_sla_pause_repository.get_active_for_ticket(db_session, t_dto.id)
    assert pause is not None
    pause.paused_at = pause.paused_at - timedelta(minutes=5)
    orm_wait = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert orm_wait is not None
    orm_wait.sla_paused_at = pause.paused_at
    due_before_reply = orm_wait.resolution_due_at
    db_session.commit()

    cust_reply = comment_service.add_comment(
        db_session,
        t_dto.id,
        CustomerCommentCreateRequest(body="Got it, thank you! One more question."),
        acting_user=fx["cust_a"],
    )
    assert cust_reply.is_internal is False

    after_reply = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert after_reply is not None
    assert after_reply.status == TicketStatus.IN_PROGRESS.value
    assert after_reply.sla_paused_at is None
    assert after_reply.waiting_paused_seconds >= 300
    assert after_reply.resolution_due_at > due_before_reply
    assert after_reply.version == 4

    hist = ticket_status_history_repository.list_for_ticket(db_session, t_dto.id)
    assert hist[-1].from_status == TicketStatus.WAITING_ON_CUSTOMER.value
    assert hist[-1].to_status == TicketStatus.IN_PROGRESS.value
    assert hist[-1].change_source == StatusChangeSource.SYSTEM_CUSTOMER_REPLY.value
    assert hist[-1].changed_by_user_id is None

    # Customer list_comments now shows 2 public comments (never internal note)
    cust_comments = comment_service.list_comments(db_session, t_dto.id, acting_user=fx["cust_a"])
    assert cust_comments.total == 2
    assert all(c.is_internal is False for c in cust_comments.items)

    # 4. Resolve ticket: Customer comment must require explicit reopen (422 TICKET_RESOLVED_REOPEN_REQUIRED)
    ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=4, status=TicketStatus.RESOLVED),
        acting_user=fx["agent_1"],
    )
    with pytest.raises(BusinessRuleError) as exc_res_comment:
        comment_service.add_comment(
            db_session,
            t_dto.id,
            CustomerCommentCreateRequest(body="Actually it broke again"),
            acting_user=fx["cust_a"],
        )
    assert exc_res_comment.value.code == "TICKET_RESOLVED_REOPEN_REQUIRED"

    still_resolved = ticket_repository.get_by_id(db_session, t_dto.id, populate_existing=True)
    assert still_resolved is not None and still_resolved.status == TicketStatus.RESOLVED.value

    # 5. Customer public reply on unassigned New ticket notifies active Team Lead
    fx["agent_1"].is_available_for_assignment = False
    fx["agent_2"].is_available_for_assignment = False
    db_session.commit()

    new_t = ticket_service.create_ticket(
        db_session,
        CustomerTicketCreateRequest(
            title="New unassigned ticket",
            description="Waiting for triage.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.LOW,
        ),
        acting_user=fx["cust_a"],
    )
    comment_service.add_comment(
        db_session,
        new_t.id,
        CustomerCommentCreateRequest(body="Adding extra screenshot context."),
        acting_user=fx["cust_a"],
    )
    lead_reply_notifs = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == new_t.id,
                Notification.recipient_user_id == fx["lead"].id,
                Notification.event_type == NotificationEventType.TICKET_REPLY.value,
            )
        ).all()
    )
    assert len(lead_reply_notifs) == 1

    # 6. Closed ticket rejects all comments (both Customer and Staff) with 422 TICKET_CLOSED
    ticket_service.transition_ticket_status(
        db_session,
        t_dto.id,
        TicketStatusTransitionRequest(version=5, status=TicketStatus.CLOSED),
        acting_user=fx["lead"],
    )
    for actor, payload in (
        (fx["cust_a"], CustomerCommentCreateRequest(body="Closed reply")),
        (fx["lead"], TicketCommentCreateRequest(body="Closed note", is_internal=True)),
    ):
        with pytest.raises(BusinessRuleError) as exc_closed:
            comment_service.add_comment(db_session, t_dto.id, payload, acting_user=actor)
        assert exc_closed.value.code == "TICKET_CLOSED"
