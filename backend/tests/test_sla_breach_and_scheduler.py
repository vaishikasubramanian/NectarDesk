"""Tests for Module 5 Checkpoint 5.2: SLA breach detection, batch auto-close, concurrency, and scheduler."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import BusinessRuleError
from app.core.security import hash_password
from app.main import create_app
from app.models import (
    Company,
    Contact,
    Notification,
    NotificationEventType,
    RoundRobinState,
    StatusChangeSource,
    Ticket,
    TicketAssignment,
    TicketCategory,
    TicketComment,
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
    ticket_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas.ticket import TicketReopenRequest
from app.services import (
    notification_service,
    scheduler_service,
    sla_service,
    ticket_service,
)

EXPECTED_TEST_DB_NAME = "nectardesk_test_db"
TEST_SECRET_KEY = "cp52-scheduler-jwt-secret-key-at-least-48-chars-1"
TEST_INVITATION_PEPPER = "cp52-scheduler-pepper-at-least-48-characters-0001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


@dataclass
class _WorkerOutcome:
    """Explicit result or exception captured from a concurrent worker thread."""

    value: Any = None
    error: BaseException | None = None


def _open_verified_test_session(test_engine: Engine) -> Session:
    """Open an independent Session bound to test_engine after verifying nectardesk_test_db."""
    session = Session(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    try:
        db_name = session.execute(text("SELECT current_database()")).scalar_one()
        if db_name != EXPECTED_TEST_DB_NAME:
            raise RuntimeError(
                f"Refusing concurrency session on '{db_name}'; expected '{EXPECTED_TEST_DB_NAME}'."
            )
        session.rollback()
        return session
    except Exception:
        session.close()
        raise


def _wait_for_pg_lock(
    test_engine: Engine,
    blocked_pid: int,
    *,
    timeout_seconds: float = 10.0,
) -> None:
    """Poll pg_stat_activity until blocked_pid waits on a PostgreSQL Lock."""
    deadline = time.monotonic() + timeout_seconds
    last_state: tuple[Any, Any, Any] | None = None
    observer = _open_verified_test_session(test_engine)
    try:
        while time.monotonic() < deadline:
            row = observer.execute(
                text(
                    "SELECT state, wait_event_type, wait_event "
                    "FROM pg_stat_activity WHERE pid = :pid"
                ),
                {"pid": blocked_pid},
            ).fetchone()
            observer.rollback()
            if row is not None:
                last_state = (row[0], row[1], row[2])
                if row[0] == "active" and row[1] == "Lock":
                    return
            time.sleep(0.01)
    finally:
        observer.close()

    raise AssertionError(
        f"Timed out waiting for PostgreSQL PID {blocked_pid} to enter wait_event_type='Lock'; "
        f"last_state={last_state}"
    )


def _cleanup_test_tree(
    test_engine: Engine,
    *,
    company_ids: list[int],
    user_ids: list[int],
) -> None:
    """Delete committed concurrency-test records in FK-safe order and assert clean removal."""
    cleanup_db = _open_verified_test_session(test_engine)
    try:
        ticket_ids: list[int] = []
        if company_ids:
            ticket_ids = list(
                cleanup_db.scalars(
                    select(Ticket.id).where(Ticket.company_id.in_(company_ids))
                ).all()
            )
        if ticket_ids or user_ids:
            if ticket_ids and user_ids:
                cleanup_db.execute(
                    delete(Notification).where(
                        Notification.ticket_id.in_(ticket_ids)
                        | Notification.recipient_user_id.in_(user_ids)
                    )
                )
            elif ticket_ids:
                cleanup_db.execute(
                    delete(Notification).where(Notification.ticket_id.in_(ticket_ids))
                )
            else:
                cleanup_db.execute(
                    delete(Notification).where(Notification.recipient_user_id.in_(user_ids))
                )

        if ticket_ids:
            cleanup_db.execute(
                delete(TicketStatusHistory).where(
                    TicketStatusHistory.ticket_id.in_(ticket_ids)
                )
            )
            cleanup_db.execute(
                delete(TicketAssignment).where(TicketAssignment.ticket_id.in_(ticket_ids))
            )
            cleanup_db.execute(
                delete(TicketSlaPause).where(TicketSlaPause.ticket_id.in_(ticket_ids))
            )
            cleanup_db.execute(
                delete(TicketComment).where(TicketComment.ticket_id.in_(ticket_ids))
            )
            cleanup_db.execute(delete(Ticket).where(Ticket.id.in_(ticket_ids)))

        rr_state = cleanup_db.get(RoundRobinState, 1)
        if rr_state is not None:
            rr_state.last_assigned_agent_id = None
            cleanup_db.flush()

        if company_ids:
            cleanup_db.execute(delete(Contact).where(Contact.company_id.in_(company_ids)))
        if user_ids:
            cleanup_db.execute(delete(User).where(User.id.in_(user_ids)))
        if company_ids:
            cleanup_db.execute(delete(User).where(User.company_id.in_(company_ids)))
            cleanup_db.execute(delete(Company).where(Company.id.in_(company_ids)))

        cleanup_db.commit()

        if company_ids:
            assert (
                cleanup_db.scalar(
                    select(func.count(Ticket.id)).where(Ticket.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                cleanup_db.scalar(
                    select(func.count(Company.id)).where(Company.id.in_(company_ids))
                )
                == 0
            )
        if user_ids:
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(User.id.in_(user_ids))
                )
                == 0
            )
    finally:
        cleanup_db.close()


def _seed_actors(db: Session, *, prefix: str) -> dict[str, Any]:
    """Seed one company, customer + contact, active agent, active lead, and admin."""
    company = Company(name=f"{prefix} Corp", domain=f"{prefix.lower()}.com", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password("Cp52!Pass123")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name=f"{prefix} Customer",
        email=f"cust-{prefix.lower()}@cp52.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name=f"{prefix} Contact",
        email=f"cust-{prefix.lower()}@cp52.com",
    )
    agent = user_repository.create(
        db,
        company_id=None,
        full_name=f"{prefix} Agent",
        email=f"agent-{prefix.lower()}@cp52.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name=f"{prefix} Lead",
        email=f"lead-{prefix.lower()}@cp52.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name=f"{prefix} Admin",
        email=f"admin-{prefix.lower()}@cp52.com",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()
    return {
        "company": company,
        "customer": customer,
        "contact": contact,
        "agent": agent,
        "lead": lead,
        "admin": admin,
    }


def _insert_ticket(
    db: Session,
    *,
    fx: dict[str, Any],
    title: str,
    status: TicketStatus,
    now: datetime,
    fr_due_at: datetime,
    res_due_at: datetime,
    first_responded_at: datetime | None = None,
    sla_paused_at: datetime | None = None,
    resolved_at: datetime | None = None,
    closed_at: datetime | None = None,
    assigned_to_id: int | None = None,
) -> Ticket:
    """Create a ticket with explicit SLA due dates and lifecycle state."""
    policy = sla_policy_repository.get_by_priority(db, TicketPriority.HIGH)
    assert policy is not None
    created_ts = now - timedelta(hours=48)
    ticket = Ticket(
        company_id=fx["company"].id,
        contact_id=fx["contact"].id,
        created_by_user_id=fx["customer"].id,
        assigned_to_id=assigned_to_id,
        sla_policy_id=policy.id,
        title=title,
        description=f"Test ticket: {title}",
        category=TicketCategory.TECHNICAL.value,
        priority=TicketPriority.HIGH.value,
        status=status.value,
        version=1,
        sla_started_at=created_ts,
        first_response_target_minutes=policy.first_response_minutes,
        resolution_target_minutes=policy.resolution_minutes,
        first_response_due_at=fr_due_at,
        resolution_due_at=res_due_at,
        sla_paused_at=sla_paused_at,
        waiting_paused_seconds=0,
        resolved_paused_seconds=0,
        first_responded_at=first_responded_at,
        resolved_at=resolved_at,
        closed_at=closed_at,
        created_at=created_ts,
        updated_at=created_ts,
    )
    db.add(ticket)
    db.flush()
    return ticket


def test_sla_breach_detection_milestones_version_and_idempotency(
    db_session: Session,
) -> None:
    """Verify FR, resolution, dual breaches, paused/completed/before-deadline exclusion, and version."""
    fx = _seed_actors(db_session, prefix="BreachSeq")
    now = datetime.now(UTC)

    # T1: Overdue first-response ONLY (res due in future)
    t1_fr_only = _insert_ticket(
        db_session,
        fx=fx,
        title="FR Only Breach",
        status=TicketStatus.OPEN,
        now=now,
        fr_due_at=now - timedelta(minutes=15),
        res_due_at=now + timedelta(hours=4),
        assigned_to_id=fx["agent"].id,
    )
    # T2: Overdue resolution ONLY (first_responded_at already satisfied)
    t2_res_only = _insert_ticket(
        db_session,
        fx=fx,
        title="Resolution Only Breach",
        status=TicketStatus.IN_PROGRESS,
        now=now,
        fr_due_at=now - timedelta(hours=5),
        res_due_at=now - timedelta(minutes=10),
        first_responded_at=now - timedelta(hours=6),
        assigned_to_id=fx["agent"].id,
    )
    # T3: Both FR and Resolution overdue
    t3_both = _insert_ticket(
        db_session,
        fx=fx,
        title="Dual Breach",
        status=TicketStatus.OPEN,
        now=now,
        fr_due_at=now - timedelta(hours=10),
        res_due_at=now - timedelta(minutes=5),
        assigned_to_id=fx["agent"].id,
    )
    # T4: Paused in Waiting on Customer -> skipped even if past due
    t4_paused = _insert_ticket(
        db_session,
        fx=fx,
        title="Paused Skip",
        status=TicketStatus.WAITING_ON_CUSTOMER,
        now=now,
        fr_due_at=now - timedelta(hours=2),
        res_due_at=now - timedelta(hours=1),
        sla_paused_at=now - timedelta(hours=3),
        assigned_to_id=fx["agent"].id,
    )
    # T5: Not overdue (exact deadline boundary and future due) -> skipped
    t5_not_due = _insert_ticket(
        db_session,
        fx=fx,
        title="Before Deadline",
        status=TicketStatus.OPEN,
        now=now,
        fr_due_at=now,
        res_due_at=now + timedelta(hours=10),
        assigned_to_id=fx["agent"].id,
    )
    # T6: Resolved & Closed tickets -> skipped even if first_responded_at is None
    t6_resolved = _insert_ticket(
        db_session,
        fx=fx,
        title="Resolved Skip",
        status=TicketStatus.RESOLVED,
        now=now,
        fr_due_at=now - timedelta(hours=10),
        res_due_at=now - timedelta(hours=2),
        resolved_at=now - timedelta(hours=3),
        assigned_to_id=fx["agent"].id,
    )
    t7_closed = _insert_ticket(
        db_session,
        fx=fx,
        title="Closed Skip",
        status=TicketStatus.CLOSED,
        now=now,
        fr_due_at=now - timedelta(hours=10),
        res_due_at=now - timedelta(hours=2),
        resolved_at=now - timedelta(days=9),
        closed_at=now - timedelta(days=1),
        assigned_to_id=fx["agent"].id,
    )
    db_session.commit()

    # Run sweep with batch_size=2 first to prove bounded batching works on 3 overdue tickets
    res_batch_1 = sla_service.sweep_overdue_sla_breaches(db_session, now=now, batch_size=2)
    assert res_batch_1.scanned_count == 2

    res_batch_2 = sla_service.sweep_overdue_sla_breaches(db_session, now=now, batch_size=2)
    assert res_batch_2.scanned_count == 1

    # Third sweep at the same timestamp finds zero unnotified overdue tickets (t5 at exact boundary skipped)
    res_batch_3 = sla_service.sweep_overdue_sla_breaches(
        db_session, now=now, batch_size=10
    )
    assert res_batch_3.scanned_count == 0
    assert res_batch_3.notifications_created == 0

    assert (
        res_batch_1.first_response_breaches + res_batch_2.first_response_breaches
    ) == 2
    assert (
        res_batch_1.resolution_breaches + res_batch_2.resolution_breaches
    ) == 2
    # (T1 FR: 2 notifs) + (T2 Res: 2 notifs) + (T3 FR+Res: 4 notifs) = 8 notifications
    assert (
        res_batch_1.notifications_created + res_batch_2.notifications_created
    ) == 8

    # Verify DB fields, status preservation, and UNCHANGED Ticket.version
    r1 = ticket_repository.get_by_id(db_session, t1_fr_only.id, populate_existing=True)
    r2 = ticket_repository.get_by_id(db_session, t2_res_only.id, populate_existing=True)
    r3 = ticket_repository.get_by_id(db_session, t3_both.id, populate_existing=True)
    r4 = ticket_repository.get_by_id(db_session, t4_paused.id, populate_existing=True)
    r5 = ticket_repository.get_by_id(db_session, t5_not_due.id, populate_existing=True)
    r6 = ticket_repository.get_by_id(db_session, t6_resolved.id, populate_existing=True)
    r7 = ticket_repository.get_by_id(db_session, t7_closed.id, populate_existing=True)
    assert all(x is not None for x in (r1, r2, r3, r4, r5, r6, r7))

    assert r1.version == 1 and r1.status == TicketStatus.OPEN.value
    assert r1.first_response_breached_at == now
    assert r1.first_response_breach_notified_at == now
    assert r1.escalated_at == now
    assert r1.resolution_breached_at is None
    assert r1.resolution_breach_notified_at is None

    assert r2.version == 1 and r2.status == TicketStatus.IN_PROGRESS.value
    assert r2.first_response_breached_at is None
    assert r2.resolution_breached_at == now
    assert r2.resolution_breach_notified_at == now
    assert r2.escalated_at == now

    assert r3.version == 1 and r3.status == TicketStatus.OPEN.value
    assert r3.first_response_breached_at == now
    assert r3.resolution_breached_at == now
    assert r3.first_response_breach_notified_at == now
    assert r3.resolution_breach_notified_at == now
    assert r3.escalated_at == now

    for untouched in (r4, r5, r6, r7):
        assert untouched.version == 1
        assert untouched.first_response_breached_at is None
        assert untouched.resolution_breached_at is None
        assert untouched.escalated_at is None

    # Escalating FR first and Resolution later preserves original escalated_at
    later = now + timedelta(hours=6)
    res_later = sla_service.sweep_overdue_sla_breaches(db_session, now=later, batch_size=10)
    assert res_later.scanned_count == 2  # r1 and r5 are now past resolution_due_at / fr_due_at
    r1_after = ticket_repository.get_by_id(db_session, t1_fr_only.id, populate_existing=True)
    assert r1_after is not None
    assert r1_after.first_response_breached_at == now
    assert r1_after.resolution_breached_at == later
    assert r1_after.escalated_at == now  # preserved from first escalation!
    assert r1_after.version == 1


def test_concurrent_sla_breach_sweeps_skip_locked_and_no_duplicates(
    test_engine: Engine,
) -> None:
    """Verify SKIP LOCKED allows concurrent sweeps to partition work with zero duplicates."""
    setup_db = _open_verified_test_session(test_engine)
    company_ids: list[int] = []
    user_ids: list[int] = []
    try:
        fx = _seed_actors(setup_db, prefix="ConcBreach")
        company_ids.append(fx["company"].id)
        user_ids.extend([fx["customer"].id, fx["agent"].id, fx["lead"].id, fx["admin"].id])

        now = datetime.now(UTC)
        t1 = _insert_ticket(
            setup_db,
            fx=fx,
            title="Concurrent Overdue 1",
            status=TicketStatus.OPEN,
            now=now,
            fr_due_at=now - timedelta(hours=2),
            res_due_at=now + timedelta(hours=10),
            assigned_to_id=fx["agent"].id,
        )
        t2 = _insert_ticket(
            setup_db,
            fx=fx,
            title="Concurrent Overdue 2",
            status=TicketStatus.OPEN,
            now=now,
            fr_due_at=now - timedelta(hours=1),
            res_due_at=now + timedelta(hours=10),
            assigned_to_id=fx["agent"].id,
        )
        setup_db.commit()
        t1_id, t2_id = t1.id, t2.id
    finally:
        setup_db.close()

    t1_locked = threading.Event()
    release_t1 = threading.Event()
    w1_outcome = _WorkerOutcome()
    w2_outcome = _WorkerOutcome()

    s1 = _open_verified_test_session(test_engine)
    s2 = _open_verified_test_session(test_engine)

    def _worker_1() -> None:
        try:
            batch = ticket_repository.lock_overdue_sla_batch(s1, now=now, batch_size=1)
            assert len(batch) == 1
            locked_ticket = batch[0]
            t1_locked.set()
            if not release_t1.wait(timeout=10.0):
                raise TimeoutError("Worker 1 timed out waiting for release_t1.")
            w1_outcome.value = sla_service.evaluate_and_record_breaches_in_tx(
                s1, locked_ticket, now=now
            )
            s1.commit()
        except BaseException as exc:
            s1.rollback()
            w1_outcome.error = exc
        finally:
            t1_locked.set()

    def _worker_2() -> None:
        try:
            if not t1_locked.wait(timeout=10.0):
                raise TimeoutError("Worker 2 timed out waiting for t1_locked.")
            w2_outcome.value = sla_service.sweep_overdue_sla_breaches(
                s2, now=now, batch_size=10
            )
        except BaseException as exc:
            s2.rollback()
            w2_outcome.error = exc

    th1 = threading.Thread(target=_worker_1, daemon=True)
    th2 = threading.Thread(target=_worker_2, daemon=True)

    try:
        th1.start()
        th2.start()

        # Worker 2 runs SKIP LOCKED while Worker 1 still holds lock on T1 -> completes without blocking!
        th2.join(timeout=10.0)
        assert not th2.is_alive(), "Worker 2 should not block under FOR UPDATE SKIP LOCKED."
        release_t1.set()
        th1.join(timeout=10.0)
        assert not th1.is_alive()

        assert w1_outcome.error is None
        assert w2_outcome.error is None
        assert w2_outcome.value.scanned_count == 1
        assert w2_outcome.value.first_response_breaches == 1

        # Verify both tickets were breached, version stayed 1, and exact 2 notifications per ticket
        verify_db = _open_verified_test_session(test_engine)
        try:
            r1 = ticket_repository.get_by_id(verify_db, t1_id)
            r2 = ticket_repository.get_by_id(verify_db, t2_id)
            assert r1 is not None and r2 is not None
            assert r1.version == 1 and r2.version == 1
            assert r1.first_response_breached_at is not None
            assert r2.first_response_breached_at is not None

            notif_count = verify_db.scalar(
                select(func.count(Notification.id)).where(
                    Notification.ticket_id.in_([t1_id, t2_id]),
                    Notification.event_type == NotificationEventType.SLA_FIRST_RESPONSE_BREACH.value,
                )
            )
            assert notif_count == 4  # (lead + agent) x 2 tickets

            # Follow-up sweep is a strict no-op
            noop = sla_service.sweep_overdue_sla_breaches(verify_db, now=now)
            assert noop.scanned_count == 0
            assert noop.notifications_created == 0
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        th1.join(timeout=5.0)
        th2.join(timeout=5.0)
        s1.close()
        s2.close()
        _cleanup_test_tree(test_engine, company_ids=company_ids, user_ids=user_ids)


def test_batch_auto_close_and_clean_session_guard(
    db_session: Session,
) -> None:
    """Verify batch 7-day auto-close, status history, version bump, and clean-session guard."""
    fx = _seed_actors(db_session, prefix="BatchClose")
    now = datetime.now(UTC)

    expired_tickets = [
        _insert_ticket(
            db_session,
            fx=fx,
            title=f"Expired Resolved {idx}",
            status=TicketStatus.RESOLVED,
            now=now,
            fr_due_at=now - timedelta(days=10),
            res_due_at=now - timedelta(days=8),
            resolved_at=now - timedelta(days=8 + idx),
            assigned_to_id=fx["agent"].id,
        )
        for idx in range(3)
    ]
    fresh_resolved = _insert_ticket(
        db_session,
        fx=fx,
        title="Fresh Resolved 3d",
        status=TicketStatus.RESOLVED,
        now=now,
        fr_due_at=now - timedelta(days=5),
        res_due_at=now - timedelta(days=2),
        resolved_at=now - timedelta(days=3),
        assigned_to_id=fx["agent"].id,
    )
    db_session.commit()

    # Clean-session guard preserved: dirty pending session must fail with RuntimeError
    fresh_resolved.title = "Dirty pending edit"
    with pytest.raises(RuntimeError, match="clean transaction"):
        ticket_service.sweep_expired_resolved_tickets(db_session, now=now, batch_size=10)

    # Now run clean batches of size 2 -> closes 2, then 1, then 0
    assert ticket_service.sweep_expired_resolved_tickets(db_session, now=now, batch_size=2) == 2
    assert ticket_service.sweep_expired_resolved_tickets(db_session, now=now, batch_size=2) == 1
    assert ticket_service.sweep_expired_resolved_tickets(db_session, now=now, batch_size=2) == 0

    for exp in expired_tickets:
        reloaded = ticket_repository.get_by_id(db_session, exp.id, populate_existing=True)
        assert reloaded is not None
        assert reloaded.status == TicketStatus.CLOSED.value
        assert reloaded.version == 2
        assert reloaded.closed_at == now
        hist = ticket_status_history_repository.list_for_ticket(db_session, exp.id)
        assert len(hist) == 1
        assert hist[0].from_status == TicketStatus.RESOLVED.value
        assert hist[0].to_status == TicketStatus.CLOSED.value
        assert hist[0].change_source == StatusChangeSource.SYSTEM_AUTO_CLOSE.value

    still_resolved = ticket_repository.get_by_id(
        db_session, fresh_resolved.id, populate_existing=True
    )
    assert still_resolved is not None and still_resolved.status == TicketStatus.RESOLVED.value


def test_concurrent_batch_auto_close_vs_reopen(
    test_engine: Engine,
) -> None:
    """Verify real PostgreSQL lock serialization between batch auto-close and reopen_ticket."""
    now = datetime.now(UTC)
    setup_db = _open_verified_test_session(test_engine)
    company_ids: list[int] = []
    user_ids: list[int] = []
    try:
        try:
            conc_fx = _seed_actors(setup_db, prefix="ConcCloseReopen")
            company_ids.append(conc_fx["company"].id)
            user_ids.extend(
                [
                    conc_fx["customer"].id,
                    conc_fx["agent"].id,
                    conc_fx["lead"].id,
                    conc_fx["admin"].id,
                ]
            )
            race_ticket = _insert_ticket(
                setup_db,
                fx=conc_fx,
                title="Auto-close vs Reopen Race",
                status=TicketStatus.RESOLVED,
                now=now,
                fr_due_at=now - timedelta(days=10),
                res_due_at=now - timedelta(days=8),
                resolved_at=now - timedelta(days=8),
                assigned_to_id=conc_fx["agent"].id,
            )
            setup_db.commit()
            race_ticket_id = race_ticket.id
            race_customer = conc_fx["customer"]
        finally:
            setup_db.close()

        sweep_locked = threading.Event()
        release_sweep = threading.Event()
        w2_pid_ready = threading.Event()
        w2_pid_box: list[int] = []
        sweep_outcome = _WorkerOutcome()
        reopen_outcome = _WorkerOutcome()

        s_sweep = _open_verified_test_session(test_engine)
        s_reopen = _open_verified_test_session(test_engine)

        def _sweep_worker() -> None:
            try:
                locked = ticket_repository.lock_next_expired_resolved(
                    s_sweep, resolved_before=now - ticket_service.REOPEN_WINDOW
                )
                assert locked is not None and locked.id == race_ticket_id
                sweep_locked.set()
                if not release_sweep.wait(timeout=10.0):
                    raise TimeoutError("Timed out waiting for release_sweep.")
                sweep_outcome.value = ticket_service.auto_close_if_expired(
                    s_sweep, locked, now=now
                )
            except BaseException as exc:
                s_sweep.rollback()
                sweep_outcome.error = exc
            finally:
                sweep_locked.set()

        def _reopen_worker() -> None:
            try:
                pid = int(s_reopen.execute(text("SELECT pg_backend_pid()")).scalar_one())
                s_reopen.execute(text("SET LOCAL lock_timeout = '10s'"))
                w2_pid_box.append(pid)
                w2_pid_ready.set()
                if not sweep_locked.wait(timeout=10.0):
                    raise TimeoutError("Timed out waiting for sweep_locked.")
                reopen_outcome.value = ticket_service.reopen_ticket(
                    s_reopen,
                    race_ticket_id,
                    TicketReopenRequest(version=1, reason="Concurrent customer reopen"),
                    acting_user=race_customer,
                )
            except BaseException as exc:
                s_reopen.rollback()
                reopen_outcome.error = exc
            finally:
                w2_pid_ready.set()

        th_sweep = threading.Thread(target=_sweep_worker, daemon=True)
        th_reopen = threading.Thread(target=_reopen_worker, daemon=True)

        try:
            th_sweep.start()
            th_reopen.start()
            assert w2_pid_ready.wait(timeout=5.0)
            assert sweep_locked.wait(timeout=5.0)
            _wait_for_pg_lock(test_engine, w2_pid_box[0])
            release_sweep.set()
            th_sweep.join(timeout=10.0)
            th_reopen.join(timeout=10.0)
            assert not th_sweep.is_alive()
            assert not th_reopen.is_alive()

            assert sweep_outcome.error is None and sweep_outcome.value is True
            assert isinstance(reopen_outcome.error, BusinessRuleError)
            assert reopen_outcome.error.code == "INVALID_TICKET_STATUS"

            verify_db = _open_verified_test_session(test_engine)
            try:
                final_t = ticket_repository.get_by_id(verify_db, race_ticket_id)
                assert final_t is not None
                assert final_t.status == TicketStatus.CLOSED.value
                assert final_t.version == 2
                hist = ticket_status_history_repository.list_for_ticket(verify_db, race_ticket_id)
                assert len(hist) == 1
                assert hist[0].change_source == StatusChangeSource.SYSTEM_AUTO_CLOSE.value
            finally:
                verify_db.close()
        finally:
            release_sweep.set()
            th_sweep.join(timeout=5.0)
            th_reopen.join(timeout=5.0)
            s_sweep.close()
            s_reopen.close()
    finally:
        _cleanup_test_tree(test_engine, company_ids=company_ids, user_ids=user_ids)


def test_scheduler_settings_lifecycle_overlap_and_failure_recovery(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify scheduler config validation, lifespan startup/shutdown, overlap skip, and recovery."""
    # 1. Settings validation for BACKGROUND_SWEEP_INTERVAL_SECONDS
    valid_cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
    )
    assert valid_cfg.BACKGROUND_SWEEP_INTERVAL_SECONDS == 60
    assert valid_cfg.ENABLE_BACKGROUND_SCHEDULER is True

    for bad_interval in (0, -10, True, False):
        with pytest.raises((ValueError, ValidationError)):
            Settings(
                _env_file=None,
                DATABASE_URL=TEST_DUMMY_DB_URL,
                TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
                SECRET_KEY=TEST_SECRET_KEY,
                INVITATION_PEPPER=TEST_INVITATION_PEPPER,
                BACKGROUND_SWEEP_INTERVAL_SECONDS=bad_interval,  # type: ignore[arg-type]
            )

    # 2. FastAPI lifespan cleanly starts, cancels, and stops scheduler on shutdown
    enabled_cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        BACKGROUND_SWEEP_INTERVAL_SECONDS=60,
        ENABLE_BACKGROUND_SCHEDULER=True,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: enabled_cfg)
    app_enabled = create_app()
    with TestClient(app_enabled):
        sched = app_enabled.state.scheduler
        assert sched is not None and sched.is_running is True
    assert app_enabled.state.scheduler is None
    assert sched.is_running is False

    disabled_cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ENABLE_BACKGROUND_SCHEDULER=False,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: disabled_cfg)
    app_disabled = create_app()
    with TestClient(app_disabled):
        assert app_disabled.state.scheduler is None

    # 3. Overlap prevention, failure isolation/recovery, and periodic asyncio ticks on nectardesk_test_db
    setup_db = _open_verified_test_session(test_engine)
    company_ids: list[int] = []
    user_ids: list[int] = []
    try:
        try:
            fx = _seed_actors(setup_db, prefix="SchedRec")
            company_ids.append(fx["company"].id)
            user_ids.extend([fx["customer"].id, fx["agent"].id, fx["lead"].id, fx["admin"].id])
            now = datetime.now(UTC)
            overdue_t = _insert_ticket(
                setup_db,
                fx=fx,
                title="Scheduler Recovery Overdue",
                status=TicketStatus.OPEN,
                now=now,
                fr_due_at=now - timedelta(hours=2),
                res_due_at=now + timedelta(hours=10),
                assigned_to_id=fx["agent"].id,
            )
            expired_t = _insert_ticket(
                setup_db,
                fx=fx,
                title="Scheduler Recovery Expired",
                status=TicketStatus.RESOLVED,
                now=now,
                fr_due_at=now - timedelta(days=10),
                res_due_at=now - timedelta(days=8),
                resolved_at=now - timedelta(days=8),
                assigned_to_id=fx["agent"].id,
            )
            setup_db.commit()
            overdue_id = overdue_t.id
            expired_id = expired_t.id
        finally:
            setup_db.close()
        def _test_session_factory() -> Session:
            return _open_verified_test_session(test_engine)

        scheduler = scheduler_service.BackgroundSweepScheduler(
            interval_seconds=0.03,
            session_factory=_test_session_factory,
        )

        # Overlap guard: held lock causes trigger_once to skip safely
        assert scheduler._execution_lock.acquire(blocking=False)
        try:
            overlap_report = scheduler.trigger_once()
            assert overlap_report.skipped_due_to_overlap is True
            assert scheduler.completed_ticks == 0
        finally:
            scheduler._execution_lock.release()

        # Failure isolation + periodic asyncio execution: fail first SLA call, succeed on second tick
        attempts = {"count": 0}
        orig_sla_sweep = sla_service.sweep_overdue_sla_breaches

        def _flaky_sla_sweep(db: Session, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("Simulated transient SLA sweep failure")
            return orig_sla_sweep(db, **kwargs)

        async def _drive_scheduler() -> None:
            with monkeypatch.context() as mp:
                mp.setattr("app.services.sla_service.sweep_overdue_sla_breaches", _flaky_sla_sweep)
                scheduler.start()
                assert scheduler.is_running is True
                deadline = time.monotonic() + 5.0
                while scheduler.completed_ticks < 2 and time.monotonic() < deadline:
                    await asyncio.sleep(0.02)
                await scheduler.stop()
                assert scheduler.is_running is False

        asyncio.run(_drive_scheduler())
        assert scheduler.error_ticks == 1
        assert scheduler.completed_ticks >= 2

        verify_db = _open_verified_test_session(test_engine)
        try:
            reloaded_overdue = ticket_repository.get_by_id(verify_db, overdue_id)
            reloaded_expired = ticket_repository.get_by_id(verify_db, expired_id)
            assert reloaded_overdue is not None and reloaded_overdue.first_response_breached_at is not None
            assert reloaded_expired is not None and reloaded_expired.status == TicketStatus.CLOSED.value
        finally:
            verify_db.close()
    finally:
        _cleanup_test_tree(test_engine, company_ids=company_ids, user_ids=user_ids)
