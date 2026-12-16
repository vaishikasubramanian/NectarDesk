"""Service and repository tests for Module 5 Checkpoint 5.1 (SLA policies & notifications)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ForbiddenError, NotFoundError
from app.core.security import hash_password
from app.models import (
    Company,
    Notification,
    NotificationEventType,
    TicketCategory,
    TicketPriority,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    notification_repository,
    round_robin_repository,
    sla_policy_repository,
    ticket_repository,
    user_repository,
)
from app.schemas.sla import SlaPolicyUpdateRequest
from app.schemas.ticket import TicketCreateRequest
from app.services import notification_service, sla_service, ticket_service


def _seed_sla_and_notification_actors(db: Session) -> dict[str, User]:
    """Seed one Customer, active/inactive Team Leads, active/inactive Agents, and Admin."""
    company = Company(name="Checkpoint 5.1 Co", domain="cp51.com", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password("Check51!Pass")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="CP51 Customer",
        email="cust@cp51.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="CP51 Contact",
        email="cust@cp51.com",
    )
    agent_active = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Active Agent",
        email="agent-active@cp51.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_inactive = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Inactive Agent",
        email="agent-inactive@cp51.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=False,
        is_available_for_assignment=False,
    )
    agent_other = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Other Agent",
        email="agent-other@cp51.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead_active = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Active Lead",
        email="lead-active@cp51.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead_inactive = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Inactive Lead",
        email="lead-inactive@cp51.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_active=False,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="CP51 Admin",
        email="admin@cp51.com",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()

    return {
        "customer": customer,
        "agent_active": agent_active,
        "agent_inactive": agent_inactive,
        "agent_other": agent_other,
        "lead_active": lead_active,
        "lead_inactive": lead_inactive,
        "admin": admin,
    }


def test_sla_policy_schemas_listing_admin_updates_and_ticket_snapshot_isolation(
    db_session: Session,
) -> None:
    """Verify SLA schema guards, 4-role auth, Admin audit metadata, and ticket snapshot isolation."""
    actors = _seed_sla_and_notification_actors(db_session)

    # 1. Schema validation: empty patch, null values, bool/str/zero, extra fields, inverted targets
    for bad_payload in (
        {},
        {"first_response_minutes": None},
        {"resolution_minutes": None},
        {"first_response_minutes": 0},
        {"first_response_minutes": -5},
        {"first_response_minutes": True},
        {"first_response_minutes": "60"},
        {"first_response_minutes": 120, "resolution_minutes": 60},
        {"first_response_minutes": 60, "extra_field": 1},
    ):
        with pytest.raises(ValidationError):
            SlaPolicyUpdateRequest.model_validate(bad_payload)

    # 2. Listing RBAC: Agent, Lead, Admin allowed; Customer denied (403)
    for staff_role in ("agent_active", "lead_active", "admin"):
        policies = sla_service.list_sla_policies(
            db_session, acting_user=actors[staff_role]
        )
        assert len(policies) == 4
        assert {p.priority for p in policies} == set(TicketPriority)

    with pytest.raises(ForbiddenError) as exc_cust_list:
        sla_service.list_sla_policies(db_session, acting_user=actors["customer"])
    assert exc_cust_list.value.code == "INSUFFICIENT_PERMISSIONS"

    with pytest.raises(ForbiddenError) as exc_inactive_list:
        sla_service.list_sla_policies(db_session, acting_user=actors["agent_inactive"])
    assert exc_inactive_list.value.code == "INACTIVE_USER"

    # 3. Create a High-priority ticket BEFORE updating the High policy (default: 240 / 1440)
    existing_ticket = ticket_service.create_ticket(
        db_session,
        TicketCreateRequest(
            title="Pre-policy-update High ticket",
            description="Must retain original SLA snapshot targets.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.HIGH,
        ),
        acting_user=actors["customer"],
    )
    assert existing_ticket.first_response_target_minutes == 240
    assert existing_ticket.resolution_target_minutes == 1440
    orig_fr_due = existing_ticket.first_response_due_at
    orig_res_due = existing_ticket.resolution_due_at

    # 4. Non-Admin roles blocked from updating SLA policies -> 403
    update_req = SlaPolicyUpdateRequest(
        first_response_minutes=90,
        resolution_minutes=480,
    )
    for forbidden_key in ("customer", "agent_active", "lead_active"):
        with pytest.raises(ForbiddenError):
            sla_service.update_sla_policy(
                db_session,
                TicketPriority.HIGH,
                update_req,
                acting_user=actors[forbidden_key],
            )

    # 5. Admin update violating existing DB companion bound (resolution < first_response) -> 422
    with pytest.raises(BusinessRuleError) as exc_inverted:
        sla_service.update_sla_policy(
            db_session,
            TicketPriority.HIGH,
            SlaPolicyUpdateRequest(resolution_minutes=120),
            acting_user=actors["admin"],
        )
    assert exc_inverted.value.code == "INVALID_SLA_TARGETS"

    # 6. Admin updates High policy -> updated_by_user_id recorded, existing ticket snapshot intact
    updated_high = sla_service.update_sla_policy(
        db_session,
        TicketPriority.HIGH,
        SlaPolicyUpdateRequest(first_response_minutes=90, resolution_minutes=480),
        acting_user=actors["admin"],
    )
    assert updated_high.priority == TicketPriority.HIGH
    assert updated_high.first_response_minutes == 90
    assert updated_high.resolution_minutes == 480
    assert updated_high.updated_by_user_id == actors["admin"].id
    assert updated_high.updated_by_user is not None
    assert updated_high.updated_by_user.id == actors["admin"].id

    # Equal boundary (resolution == first_response) is valid via partial update
    partial_high = sla_service.update_sla_policy(
        db_session,
        TicketPriority.HIGH,
        SlaPolicyUpdateRequest(first_response_minutes=480),
        acting_user=actors["admin"],
    )
    assert partial_high.first_response_minutes == 480
    assert partial_high.resolution_minutes == 480

    # Reload existing ticket: original targets and due timestamps are untouched
    reloaded_existing = ticket_repository.get_by_id(
        db_session, existing_ticket.id, populate_existing=True
    )
    assert reloaded_existing is not None
    assert reloaded_existing.first_response_target_minutes == 240
    assert reloaded_existing.resolution_target_minutes == 1440
    assert reloaded_existing.first_response_due_at == orig_fr_due
    assert reloaded_existing.resolution_due_at == orig_res_due

    # New ticket created AFTER policy update snapshots the new High targets (480 / 480)
    new_ticket = ticket_service.create_ticket(
        db_session,
        TicketCreateRequest(
            title="Post-policy-update High ticket",
            description="Must snapshot updated High SLA targets.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.HIGH,
        ),
        acting_user=actors["customer"],
    )
    assert new_ticket.first_response_target_minutes == 480
    assert new_ticket.resolution_target_minutes == 480

    # Repository row-lock helper works as expected
    locked = sla_policy_repository.get_by_priority_for_update(
        db_session, TicketPriority.LOW
    )
    assert locked is not None and locked.priority == TicketPriority.LOW
    db_session.rollback()


def test_notification_listing_unread_count_ownership_and_idempotent_mark_read(
    db_session: Session,
) -> None:
    """Verify pagination, unread filtering, unread counts, cross-user denial, and idempotency."""
    actors = _seed_sla_and_notification_actors(db_session)

    # Create a ticket (generates 1 NEW_TICKET for lead_active + 1 TICKET_ASSIGNED for agent_active)
    ticket = ticket_service.create_ticket(
        db_session,
        TicketCreateRequest(
            title="Notification feed ticket",
            description="Testing pagination, unread filtering, and mark read.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.MEDIUM,
        ),
        acting_user=actors["customer"],
    )

    t0 = datetime.now(UTC) - timedelta(minutes=10)
    # Seed 3 additional deterministic notifications for customer with staggered created_at
    cust_n1 = notification_repository.create(
        db_session,
        recipient_user_id=actors["customer"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.TICKET_REPLY,
        title="Reply 1",
        message="First reply message",
        created_at=t0,
    )
    cust_n2 = notification_repository.create(
        db_session,
        recipient_user_id=actors["customer"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.TICKET_REPLY,
        title="Reply 2",
        message="Second reply message",
        created_at=t0 + timedelta(minutes=1),
    )
    cust_n3 = notification_repository.create(
        db_session,
        recipient_user_id=actors["customer"].id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.TICKET_REPLY,
        title="Reply 3",
        message="Third reply message",
        created_at=t0 + timedelta(minutes=2),
    )
    db_session.commit()

    # Unread count & pagination (newest first: n3, n2, n1)
    assert (
        notification_service.get_unread_count(
            db_session, acting_user=actors["customer"]
        ).unread_count
        == 3
    )
    assert (
        notification_service.get_unread_count(
            db_session, acting_user=actors["lead_active"]
        ).unread_count
        == 1
    )

    page_1 = notification_service.list_notifications(
        db_session,
        acting_user=actors["customer"],
        limit=2,
        offset=0,
    )
    assert page_1.total == 3
    assert [item.id for item in page_1.items] == [cust_n3.id, cust_n2.id]
    assert "dedup_key" not in page_1.items[0].model_dump()

    page_2 = notification_service.list_notifications(
        db_session,
        acting_user=actors["customer"],
        limit=2,
        offset=2,
    )
    assert page_2.total == 3
    assert [item.id for item in page_2.items] == [cust_n1.id]

    # Cross-user access denial -> 403 INSUFFICIENT_PERMISSIONS; missing ID -> 404
    with pytest.raises(ForbiddenError) as exc_cross:
        notification_service.mark_notification_read(
            db_session, cust_n1.id, acting_user=actors["agent_other"]
        )
    assert exc_cross.value.code == "INSUFFICIENT_PERMISSIONS"

    with pytest.raises(NotFoundError):
        notification_service.mark_notification_read(
            db_session, 99999999, acting_user=actors["customer"]
        )

    # Mark one read + idempotent repeat preserves original read_at
    marked = notification_service.mark_notification_read(
        db_session, cust_n2.id, acting_user=actors["customer"]
    )
    assert marked.is_read is True
    assert marked.read_at is not None

    marked_again = notification_service.mark_notification_read(
        db_session, cust_n2.id, acting_user=actors["customer"]
    )
    assert marked_again.is_read is True
    assert marked_again.read_at == marked.read_at

    # Unread count is now 2 and unread_only filter omits cust_n2
    assert (
        notification_service.get_unread_count(
            db_session, acting_user=actors["customer"]
        ).unread_count
        == 2
    )
    unread_page = notification_service.list_notifications(
        db_session,
        acting_user=actors["customer"],
        unread_only=True,
    )
    assert unread_page.total == 2
    assert [item.id for item in unread_page.items] == [cust_n3.id, cust_n1.id]

    # Mark all read + idempotent second call
    mark_all = notification_service.mark_all_notifications_read(
        db_session, acting_user=actors["customer"]
    )
    assert mark_all.marked_count == 2
    assert (
        notification_service.get_unread_count(
            db_session, acting_user=actors["customer"]
        ).unread_count
        == 0
    )

    mark_all_again = notification_service.mark_all_notifications_read(
        db_session, acting_user=actors["customer"]
    )
    assert mark_all_again.marked_count == 0

    # Other users' notifications untouched
    assert (
        notification_service.get_unread_count(
            db_session, acting_user=actors["lead_active"]
        ).unread_count
        == 1
    )


def test_sla_breach_notification_recipients_and_deduplication(
    db_session: Session,
) -> None:
    """Verify SLA breach alerts target active Team Leads + active assigned agent only once."""
    actors = _seed_sla_and_notification_actors(db_session)

    # Ticket assigned to agent_active
    ticket = ticket_service.create_ticket(
        db_session,
        TicketCreateRequest(
            title="Breach escalation test ticket",
            description="Testing SLA breach recipient selection and deduplication.",
            category=TicketCategory.BUG,
            priority=TicketPriority.URGENT,
        ),
        acting_user=actors["customer"],
    )
    assert ticket.assigned_to_id == actors["agent_active"].id
    orm_ticket = ticket_repository.get_by_id(db_session, ticket.id)
    assert orm_ticket is not None

    now = datetime.now(UTC)

    # 1. First-Response breach -> notifies active Team Lead + active assigned Agent ONLY
    fr_recipients = notification_service.notify_sla_breach_in_tx(
        db_session,
        orm_ticket,
        event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        now=now,
    )
    assert set(fr_recipients) == {
        actors["lead_active"].id,
        actors["agent_active"].id,
    }
    assert actors["lead_inactive"].id not in fr_recipients
    assert actors["admin"].id not in fr_recipients
    assert actors["agent_other"].id not in fr_recipients
    assert actors["customer"].id not in fr_recipients

    # Repeating the same breach event is strictly deduplicated (0 new rows)
    fr_repeat = notification_service.notify_sla_breach_in_tx(
        db_session,
        orm_ticket,
        event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        now=now + timedelta(minutes=1),
    )
    assert fr_repeat == []

    # 2. Resolution breach on same ticket emits distinct SLA_RESOLUTION_BREACH alerts
    res_recipients = notification_service.notify_sla_breach_in_tx(
        db_session,
        orm_ticket,
        event_type=NotificationEventType.SLA_RESOLUTION_BREACH,
        now=now + timedelta(minutes=5),
    )
    assert set(res_recipients) == {
        actors["lead_active"].id,
        actors["agent_active"].id,
    }

    # 3. Inactive assigned agent is skipped, while active Team Leads still receive alerts
    orm_ticket.assigned_to_id = actors["agent_inactive"].id
    db_session.flush()
    # Create a second unassigned ticket to confirm unassigned path cleanly too
    orm_ticket.assigned_to_id = None
    db_session.flush()
    # Re-test on a new ticket with inactive assignee
    orm_ticket_2 = ticket_repository.create(
        db_session,
        company_id=orm_ticket.company_id,
        contact_id=orm_ticket.contact_id,
        created_by_user_id=actors["customer"].id,
        assigned_to_id=actors["agent_inactive"].id,
        sla_policy_id=orm_ticket.sla_policy_id,
        title="Inactive assignee breach ticket",
        description="Should alert Team Lead only.",
        category=TicketCategory.GENERAL,
        priority=TicketPriority.MEDIUM,
        status="Open",
        sla_started_at=now,
        first_response_target_minutes=480,
        resolution_target_minutes=2880,
        first_response_due_at=now - timedelta(minutes=10),
        resolution_due_at=now + timedelta(hours=24),
        created_at=now,
    )
    inact_recipients = notification_service.notify_sla_breach_in_tx(
        db_session,
        orm_ticket_2,
        event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        now=now,
    )
    assert inact_recipients == [actors["lead_active"].id]
    db_session.commit()

    # Confirm exact persisted breach notification count on ticket 1:
    # 2 recipients x 2 distinct breach types = 4 breach rows
    breach_rows = list(
        db_session.scalars(
            select(Notification).where(
                Notification.ticket_id == ticket.id,
                Notification.event_type.in_(
                    [
                        NotificationEventType.SLA_FIRST_RESPONSE_BREACH.value,
                        NotificationEventType.SLA_RESOLUTION_BREACH.value,
                    ]
                ),
            )
        ).all()
    )
    assert len(breach_rows) == 4
