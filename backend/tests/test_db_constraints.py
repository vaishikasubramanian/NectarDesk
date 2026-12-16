"""PostgreSQL schema constraint, composite FK, and ORM deletion tests on nectardesk_test_db."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    AssignmentType,
    Company,
    Contact,
    Notification,
    NotificationEventType,
    SlaPolicy,
    StatusChangeSource,
    Ticket,
    TicketAssignment,
    TicketAttachment,
    TicketCategory,
    TicketComment,
    TicketPriority,
    TicketSlaPause,
    TicketStatus,
    TicketStatusHistory,
    User,
    UserRole,
)


def _create_company(db: Session, name: str = "Acme Corp") -> Company:
    company = Company(name=name)
    db.add(company)
    db.flush()
    return company


def _create_user(
    db: Session,
    *,
    email: str,
    role: str = UserRole.CUSTOMER,
    company_id: int | None = None,
    full_name: str = "Test User",
) -> User:
    user = User(
        company_id=company_id,
        full_name=full_name,
        email=email,
        password_hash="$argon2id$placeholder_hash_for_db_tests_only",
        role=role,
    )
    db.add(user)
    db.flush()
    return user


def _create_contact(
    db: Session,
    *,
    company_id: int,
    email: str,
    full_name: str = "Contact Person",
    user_id: int | None = None,
) -> Contact:
    contact = Contact(
        company_id=company_id,
        user_id=user_id,
        full_name=full_name,
        email=email,
    )
    db.add(contact)
    db.flush()
    return contact


def _create_ticket(
    db: Session,
    *,
    company_id: int,
    contact_id: int,
    created_by_user_id: int,
    assigned_to_id: int | None = None,
    sla_policy_id: int | None = None,
    status: str = TicketStatus.NEW,
    sla_paused_at: datetime | None = None,
    resolved_at: datetime | None = None,
    closed_at: datetime | None = None,
) -> Ticket:
    now = datetime.now(UTC)
    ticket = Ticket(
        company_id=company_id,
        contact_id=contact_id,
        created_by_user_id=created_by_user_id,
        assigned_to_id=assigned_to_id,
        sla_policy_id=sla_policy_id,
        title="Sample Support Ticket",
        description="Detailed ticket description",
        category=TicketCategory.TECHNICAL,
        priority=TicketPriority.HIGH,
        status=status,
        sla_started_at=now,
        first_response_target_minutes=240,
        resolution_target_minutes=1440,
        first_response_due_at=now + timedelta(hours=4),
        resolution_due_at=now + timedelta(hours=24),
        sla_paused_at=sla_paused_at,
        resolved_at=resolved_at,
        closed_at=closed_at,
    )
    db.add(ticket)
    db.flush()
    return ticket


def test_case_insensitive_uniqueness(db_session: Session) -> None:
    """Verify case-insensitive unique indexes on companies.name, users.email, and contacts."""
    c1 = _create_company(db_session, "Acme Logistics")
    c2 = _create_company(db_session, "Beacon Health")

    # Duplicate company name differing only in case
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Company(name="acme logistics"))
            db_session.flush()

    # Duplicate user email differing only in case
    _create_user(db_session, email="Alice@Acme.com", role=UserRole.CUSTOMER, company_id=c1.id)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                User(
                    company_id=c2.id,
                    full_name="Alice Two",
                    email="alice@acme.com",
                    password_hash="hash",
                    role=UserRole.CUSTOMER,
                )
            )
            db_session.flush()

    # Same contact email allowed across two different companies, rejected within same company
    _create_contact(db_session, company_id=c1.id, email="shared@client.com")
    _create_contact(db_session, company_id=c2.id, email="shared@client.com")
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(Contact(company_id=c1.id, full_name="Dup", email="SHARED@CLIENT.COM"))
            db_session.flush()


def test_user_role_and_company_constraints(db_session: Session) -> None:
    """Verify Customer requires company_id while internal staff require company_id IS NULL."""
    company = _create_company(db_session, "Rule Co")

    # Customer without company_id -> rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                User(
                    company_id=None,
                    full_name="Orphan Customer",
                    email="orphan@rule.com",
                    password_hash="hash",
                    role=UserRole.CUSTOMER,
                )
            )
            db_session.flush()

    # Support Agent with company_id -> rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                User(
                    company_id=company.id,
                    full_name="Bound Agent",
                    email="agent@rule.com",
                    password_hash="hash",
                    role=UserRole.SUPPORT_AGENT,
                )
            )
            db_session.flush()

    # Invalid role -> rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                User(
                    company_id=None,
                    full_name="Bad Role",
                    email="bad@rule.com",
                    password_hash="hash",
                    role="SuperAdmin",
                )
            )
            db_session.flush()


def test_cross_company_contact_user_and_ticket_rejected(db_session: Session) -> None:
    """Verify composite FKs block cross-company Contact-User and Ticket-Contact links."""
    comp_a = _create_company(db_session, "Company A")
    comp_b = _create_company(db_session, "Company B")

    user_a = _create_user(db_session, email="a@compa.com", role=UserRole.CUSTOMER, company_id=comp_a.id)
    user_b = _create_user(db_session, email="b@compb.com", role=UserRole.CUSTOMER, company_id=comp_b.id)
    contact_b = _create_contact(db_session, company_id=comp_b.id, email="cb@compb.com", user_id=user_b.id)

    # Linking Contact in Company A to User in Company B -> rejected by fk_contacts_user_company
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                Contact(
                    company_id=comp_a.id,
                    user_id=user_b.id,
                    full_name="Mismatch",
                    email="mismatch@compa.com",
                )
            )
            db_session.flush()

    # Ticket in Company A referencing Contact in Company B -> rejected by fk_tickets_contact_company
    now = datetime.now(UTC)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                Ticket(
                    company_id=comp_a.id,
                    contact_id=contact_b.id,
                    created_by_user_id=user_a.id,
                    title="Cross-tenant ticket",
                    description="Should fail at DB level",
                    category=TicketCategory.BILLING,
                    priority=TicketPriority.MEDIUM,
                    status=TicketStatus.NEW,
                    sla_started_at=now,
                    first_response_target_minutes=480,
                    resolution_target_minutes=2880,
                    first_response_due_at=now + timedelta(hours=8),
                    resolution_due_at=now + timedelta(hours=48),
                )
            )
            db_session.flush()


def test_ticket_lifecycle_and_pause_status_constraints(db_session: Session) -> None:
    """Verify chk_tickets_pause_status and chk_tickets_lifecycle_timestamps."""
    company = _create_company(db_session, "Lifecycle Co")
    customer = _create_user(db_session, email="cust@life.com", role=UserRole.CUSTOMER, company_id=company.id)
    contact = _create_contact(db_session, company_id=company.id, email="cust@life.com", user_id=customer.id)
    now = datetime.now(UTC)

    # Waiting on Customer without sla_paused_at -> rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            _create_ticket(
                db_session,
                company_id=company.id,
                contact_id=contact.id,
                created_by_user_id=customer.id,
                status=TicketStatus.WAITING_ON_CUSTOMER,
                sla_paused_at=None,
            )

    # Closed without resolved_at -> rejected (resolved_at must be preserved on Closed)
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            _create_ticket(
                db_session,
                company_id=company.id,
                contact_id=contact.id,
                created_by_user_id=customer.id,
                status=TicketStatus.CLOSED,
                resolved_at=None,
                closed_at=now,
            )

    # Valid Resolved -> Closed transition preserving resolved_at succeeds
    ticket = _create_ticket(
        db_session,
        company_id=company.id,
        contact_id=contact.id,
        created_by_user_id=customer.id,
        status=TicketStatus.RESOLVED,
        resolved_at=now - timedelta(days=8),
    )
    ticket.status = TicketStatus.CLOSED
    ticket.closed_at = now
    db_session.flush()
    assert ticket.resolved_at is not None and ticket.closed_at is not None


def test_partial_unique_indexes_and_notification_consistency(db_session: Session) -> None:
    """Verify single active pause, single active assignment, dedup_key, and read consistency."""
    company = _create_company(db_session, "Partial Co")
    customer = _create_user(db_session, email="c@p.com", role=UserRole.CUSTOMER, company_id=company.id)
    agent1 = _create_user(db_session, email="a1@p.com", role=UserRole.SUPPORT_AGENT)
    agent2 = _create_user(db_session, email="a2@p.com", role=UserRole.SUPPORT_AGENT)
    contact = _create_contact(db_session, company_id=company.id, email="c@p.com", user_id=customer.id)
    ticket = _create_ticket(
        db_session,
        company_id=company.id,
        contact_id=contact.id,
        created_by_user_id=customer.id,
        assigned_to_id=agent1.id,
    )
    now = datetime.now(UTC)

    # 1. Duplicate active SLA pause rejected
    p1 = TicketSlaPause(ticket_id=ticket.id, paused_at=now)
    db_session.add(p1)
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                TicketSlaPause(ticket_id=ticket.id, paused_at=now + timedelta(minutes=5))
            )
            db_session.flush()

    # Closing first pause allows opening a second pause
    p1 = db_session.scalar(select(TicketSlaPause).where(TicketSlaPause.ticket_id == ticket.id))
    assert p1 is not None
    p1.resumed_at = now + timedelta(minutes=10)
    p1.duration_seconds = 600
    db_session.flush()
    db_session.add(TicketSlaPause(ticket_id=ticket.id, paused_at=now + timedelta(minutes=20)))
    db_session.flush()

    # 2. Duplicate active assignment rejected; ending prior allows reassignment
    a1 = TicketAssignment(
        ticket_id=ticket.id,
        assigned_to_id=agent1.id,
        assignment_type=AssignmentType.ROUND_ROBIN,
        assigned_at=now,
    )
    db_session.add(a1)
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                TicketAssignment(
                    ticket_id=ticket.id,
                    assigned_to_id=agent2.id,
                    assignment_type=AssignmentType.MANUAL,
                    assigned_at=now + timedelta(minutes=1),
                )
            )
            db_session.flush()

    a1 = db_session.scalar(select(TicketAssignment).where(TicketAssignment.ticket_id == ticket.id))
    assert a1 is not None
    a1.ended_at = now + timedelta(minutes=2)
    db_session.flush()
    db_session.add(
        TicketAssignment(
            ticket_id=ticket.id,
            assigned_to_id=agent2.id,
            assignment_type=AssignmentType.MANUAL,
            assigned_at=now + timedelta(minutes=2),
        )
    )
    db_session.flush()

    # 3. Duplicate dedup_key rejected & read consistency enforced
    db_session.add(
        Notification(
            recipient_user_id=agent1.id,
            ticket_id=ticket.id,
            event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
            title="SLA Breach",
            message="Breached",
            dedup_key=f"sla_fr:{ticket.id}:{agent1.id}",
        )
    )
    db_session.flush()
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                Notification(
                    recipient_user_id=agent1.id,
                    ticket_id=ticket.id,
                    event_type=NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
                    title="SLA Breach Dup",
                    message="Breached again",
                    dedup_key=f"sla_fr:{ticket.id}:{agent1.id}",
                )
            )
            db_session.flush()

    # is_read=True without read_at -> rejected
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                Notification(
                    recipient_user_id=agent1.id,
                    ticket_id=ticket.id,
                    event_type=NotificationEventType.TICKET_ASSIGNED,
                    title="Bad Read State",
                    message="Missing read_at",
                    is_read=True,
                    read_at=None,
                )
            )
            db_session.flush()


def test_attachment_comment_ticket_consistency_and_deletions(db_session: Session) -> None:
    """Verify composite comment-ticket FK, ON DELETE SET NULL (comment_id), and loaded Ticket delete."""
    company = _create_company(db_session, "Attach Co")
    customer = _create_user(db_session, email="c@att.com", role=UserRole.CUSTOMER, company_id=company.id)
    agent = _create_user(db_session, email="a@att.com", role=UserRole.SUPPORT_AGENT)
    contact = _create_contact(db_session, company_id=company.id, email="c@att.com", user_id=customer.id)
    policy = db_session.scalar(
        select(SlaPolicy).where(SlaPolicy.priority == TicketPriority.HIGH.value)
    )
    if policy is None:
        policy = SlaPolicy(
            priority=TicketPriority.HIGH,
            first_response_minutes=240,
            resolution_minutes=1440,
        )
        db_session.add(policy)
        db_session.flush()

    t1 = _create_ticket(
        db_session,
        company_id=company.id,
        contact_id=contact.id,
        created_by_user_id=customer.id,
        assigned_to_id=agent.id,
        sla_policy_id=policy.id,
    )
    t2 = _create_ticket(
        db_session,
        company_id=company.id,
        contact_id=contact.id,
        created_by_user_id=customer.id,
        sla_policy_id=policy.id,
    )

    c_on_t2 = TicketComment(ticket_id=t2.id, author_id=customer.id, body="Comment on ticket 2")
    db_session.add(c_on_t2)
    db_session.flush()

    # Attachment on t1 referencing comment on t2 -> rejected by fk_ticket_attachments_comment_ticket
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                TicketAttachment(
                    ticket_id=t1.id,
                    comment_id=c_on_t2.id,
                    uploaded_by_user_id=customer.id,
                    original_filename="wrong.pdf",
                    stored_filename="uuid-wrong-pdf",
                    content_type="application/pdf",
                    file_size_bytes=1024,
                )
            )
            db_session.flush()

    # Valid attachment on t1 linked to comment on t1; deleting comment sets comment_id = NULL
    c_on_t1 = TicketComment(ticket_id=t1.id, author_id=agent.id, body="Comment on ticket 1")
    db_session.add(c_on_t1)
    db_session.flush()
    att = TicketAttachment(
        ticket_id=t1.id,
        comment_id=c_on_t1.id,
        uploaded_by_user_id=agent.id,
        original_filename="logs.txt",
        stored_filename="uuid-logs-txt",
        content_type="text/plain",
        file_size_bytes=512,
    )
    db_session.add(att)
    db_session.flush()
    att_id = att.id

    # Pre-load comment.attachments to verify ORM cascade="save-update, merge" preserves attachment
    assert len(c_on_t1.attachments) == 1
    db_session.delete(c_on_t1)
    db_session.flush()
    preserved_att = db_session.get(TicketAttachment, att_id)
    assert preserved_att is not None
    assert preserved_att.ticket_id == t1.id
    assert preserved_att.comment_id is None

    # Populate and pre-load all 6 Ticket child collections, then delete Ticket cleanly
    db_session.add_all(
        [
            TicketSlaPause(ticket_id=t1.id, paused_at=datetime.now(UTC)),
            TicketComment(ticket_id=t1.id, author_id=agent.id, body="Internal note", is_internal=True),
            TicketStatusHistory(
                ticket_id=t1.id,
                from_status=None,
                to_status=TicketStatus.NEW,
                change_source=StatusChangeSource.USER,
                changed_by_user_id=customer.id,
            ),
            TicketAssignment(
                ticket_id=t1.id,
                assigned_to_id=agent.id,
                assignment_type=AssignmentType.ROUND_ROBIN,
            ),
            Notification(
                recipient_user_id=agent.id,
                ticket_id=t1.id,
                event_type=NotificationEventType.TICKET_ASSIGNED,
                title="Assigned",
                message="Assigned to you",
            ),
        ]
    )
    db_session.flush()

    # Force-load all 6 child collections into session before deleting Ticket
    _ = (
        t1.sla_pauses,
        t1.comments,
        t1.attachments,
        t1.status_history,
        t1.assignments,
        t1.notifications,
    )
    t1_id = t1.id
    db_session.delete(t1)
    db_session.flush()
    assert db_session.get(Ticket, t1_id) is None

    # ON DELETE SET NULL on SlaPolicy preserves Ticket and target snapshots
    db_session.delete(policy)
    db_session.flush()
    refreshed_t2 = db_session.get(Ticket, t2.id)
    assert refreshed_t2 is not None
    assert refreshed_t2.sla_policy_id is None
    assert refreshed_t2.first_response_target_minutes == 240

    # ON DELETE RESTRICT prevents deleting a Company that owns tickets
    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.delete(company)
            db_session.flush()
    assert db_session.get(Company, company.id) is not None
