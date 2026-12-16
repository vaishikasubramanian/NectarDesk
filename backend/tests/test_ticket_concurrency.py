"""Deterministic PostgreSQL concurrency and rollback tests for Stage 4.3 Checkpoint 3."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import threading
import time
from typing import Any

import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ConflictError, ForbiddenError
from app.core.security import hash_password
from app.models import (
    AssignmentType,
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
    company_repository,
    contact_repository,
    round_robin_repository,
    ticket_assignment_repository,
    ticket_repository,
    ticket_sla_pause_repository,
    ticket_status_history_repository,
    user_repository,
)
from app.schemas.comment import CustomerCommentCreateRequest
from app.schemas.company import CompanyUpdateRequest
from app.schemas.ticket import (
    CustomerTicketCreateRequest,
    TicketAssignRequest,
    TicketReopenRequest,
    TicketStatusTransitionRequest,
    TicketUpdateRequest,
)
from app.services import (
    assignment_service,
    comment_service,
    company_service,
    notification_service,
    ticket_service,
)

EXPECTED_TEST_DB_NAME = "nectardesk_test_db"


@dataclass
class _WorkerOutcome:
    """Explicit result/exception container for worker-thread execution."""

    value: Any = None
    error: BaseException | None = None


def _open_verified_test_session(test_engine: Engine) -> Session:
    """Open an independent Session on test_engine after verifying current_database()."""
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
    """Poll pg_stat_activity until blocked_pid is waiting on a PostgreSQL Lock."""
    deadline = time.monotonic() + timeout_seconds
    last_observed: tuple[Any, Any, Any] | None = None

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
                last_observed = (row[0], row[1], row[2])
                if row[0] == "active" and row[1] == "Lock":
                    return
            time.sleep(0.01)
    finally:
        observer.close()

    raise AssertionError(
        f"Timed out after {timeout_seconds}s waiting for PostgreSQL PID {blocked_pid} "
        f"to enter wait_event_type='Lock'; last pg_stat_activity state={last_observed}."
    )


def _cleanup_ticket_concurrency_tree(
    test_engine: Engine,
    *,
    company_ids: list[int],
    user_ids: list[int],
) -> None:
    """Delete committed ticket concurrency test records in FK-safe order and assert empty."""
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

        # Clear round_robin_state pointer before removing created Support Agents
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
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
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


def _seed_committed_ticket_actor_pool(
    test_engine: Engine,
    *,
    prefix: str,
) -> dict[str, Any]:
    """Commit two companies, contacts, customers, 3 agents, lead, and admin."""
    setup_db = _open_verified_test_session(test_engine)
    try:
        co_a = Company(name=f"{prefix} Alpha Co", is_active=True)
        co_b = Company(name=f"{prefix} Beta Co", is_active=True)
        setup_db.add_all([co_a, co_b])
        setup_db.flush()

        pw = hash_password("ConcurTest!123")
        cust_a = user_repository.create(
            setup_db,
            company_id=co_a.id,
            full_name=f"{prefix} Customer A",
            email=f"{prefix.lower()}-custa@concur.com",
            password_hash=pw,
            role=UserRole.CUSTOMER,
            is_active=True,
            is_available_for_assignment=False,
        )
        cust_b = user_repository.create(
            setup_db,
            company_id=co_b.id,
            full_name=f"{prefix} Customer B",
            email=f"{prefix.lower()}-custb@concur.com",
            password_hash=pw,
            role=UserRole.CUSTOMER,
            is_active=True,
            is_available_for_assignment=False,
        )
        contact_a = contact_repository.create(
            setup_db,
            company_id=co_a.id,
            user_id=cust_a.id,
            full_name=f"{prefix} Contact A",
            email=f"{prefix.lower()}-custa@concur.com",
            is_active=True,
        )
        contact_b = contact_repository.create(
            setup_db,
            company_id=co_b.id,
            user_id=cust_b.id,
            full_name=f"{prefix} Contact B",
            email=f"{prefix.lower()}-custb@concur.com",
            is_active=True,
        )
        agent_1 = user_repository.create(
            setup_db,
            company_id=None,
            full_name=f"{prefix} Agent 1",
            email=f"{prefix.lower()}-ag1@concur.com",
            password_hash=pw,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        agent_2 = user_repository.create(
            setup_db,
            company_id=None,
            full_name=f"{prefix} Agent 2",
            email=f"{prefix.lower()}-ag2@concur.com",
            password_hash=pw,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        agent_3 = user_repository.create(
            setup_db,
            company_id=None,
            full_name=f"{prefix} Agent 3",
            email=f"{prefix.lower()}-ag3@concur.com",
            password_hash=pw,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=False,
        )
        lead = user_repository.create(
            setup_db,
            company_id=None,
            full_name=f"{prefix} Lead",
            email=f"{prefix.lower()}-lead@concur.com",
            password_hash=pw,
            role=UserRole.TEAM_LEAD,
            is_active=True,
            is_available_for_assignment=False,
        )
        admin = user_repository.create(
            setup_db,
            company_id=None,
            full_name=f"{prefix} Admin",
            email=f"{prefix.lower()}-admin@concur.com",
            password_hash=pw,
            role=UserRole.ADMIN,
            is_active=True,
            is_available_for_assignment=False,
        )

        rr_state = round_robin_repository.get_state_for_update(setup_db)
        round_robin_repository.update_last_assigned(
            setup_db, rr_state, None, updated_at=datetime.now(UTC)
        )
        setup_db.commit()

        user_ids = [
            cust_a.id,
            cust_b.id,
            agent_1.id,
            agent_2.id,
            agent_3.id,
            lead.id,
            admin.id,
        ]
        # Expunge so detached User instances stay readable across worker threads
        for obj in (co_a, co_b, cust_a, cust_b, contact_a, contact_b, agent_1, agent_2, agent_3, lead, admin):
            setup_db.expunge(obj)

        return {
            "company_ids": [co_a.id, co_b.id],
            "user_ids": user_ids,
            "co_a": co_a,
            "co_b": co_b,
            "cust_a": cust_a,
            "cust_b": cust_b,
            "contact_a": contact_a,
            "contact_b": contact_b,
            "agent_1": agent_1,
            "agent_2": agent_2,
            "agent_3": agent_3,
            "lead": lead,
            "admin": admin,
        }
    finally:
        setup_db.close()


def test_concurrent_round_robin_ticket_creation(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify FOR UPDATE serializes simultaneous customer ticket creations cleanly across agents."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="RRConcur")
    session1 = _open_verified_test_session(test_engine)
    session2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}

    t1_holding_lock = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()

    real_get_rr = round_robin_repository.get_state_for_update

    def _sync_rr(db: Session) -> RoundRobinState:
        if db is session1:
            state = real_get_rr(db)
            t1_holding_lock.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            return state
        if db is session2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_rr(db)
        return real_get_rr(db)

    monkeypatch.setattr(
        "app.services.assignment_service.round_robin_repository.get_state_for_update",
        _sync_rr,
    )

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _w1() -> None:
        try:
            out1.value = ticket_service.create_ticket(
                session1,
                CustomerTicketCreateRequest(
                    title="Concurrent RR Ticket 1",
                    description="Customer A concurrent ticket submission.",
                    category=TicketCategory.TECHNICAL,
                    priority=TicketPriority.HIGH,
                ),
                acting_user=fx["cust_a"],
            )
        except BaseException as exc:  # noqa: BLE001
            out1.error = exc

    def _w2() -> None:
        try:
            out2.value = ticket_service.create_ticket(
                session2,
                CustomerTicketCreateRequest(
                    title="Concurrent RR Ticket 2",
                    description="Customer B concurrent ticket submission.",
                    category=TicketCategory.BILLING,
                    priority=TicketPriority.MEDIUM,
                ),
                acting_user=fx["cust_b"],
            )
        except BaseException as exc:  # noqa: BLE001
            out2.error = exc

    t1 = threading.Thread(target=_w1, name="rr-create-1")
    t2 = threading.Thread(target=_w2, name="rr-create-2")

    try:
        t1.start()
        assert t1_holding_lock.wait(timeout=5.0), "Worker 1 never acquired round_robin_state lock."

        t2.start()
        assert t2_about_to_lock.wait(timeout=5.0), "Worker 2 never reached round_robin_state lock."
        _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
        assert out2.value is None and out2.error is None

        release_t1.set()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        assert not t1.is_alive() and not t2.is_alive()

        assert out1.error is None, f"Worker 1 failed: {out1.error!r}"
        assert out2.error is None, f"Worker 2 failed: {out2.error!r}"
        assert out1.value.assigned_to_id == fx["agent_1"].id
        assert out2.value.assigned_to_id == fx["agent_2"].id
        assert out1.value.status == TicketStatus.OPEN
        assert out2.value.status == TicketStatus.OPEN

        verify_db = _open_verified_test_session(test_engine)
        try:
            rr = verify_db.get(RoundRobinState, 1)
            assert rr is not None and rr.last_assigned_agent_id == fx["agent_2"].id
            assigns = list(
                verify_db.scalars(
                    select(TicketAssignment).where(
                        TicketAssignment.ticket_id.in_([out1.value.id, out2.value.id])
                    )
                ).all()
            )
            assert len(assigns) == 2
            assert {a.assigned_to_id for a in assigns} == {
                fx["agent_1"].id,
                fx["agent_2"].id,
            }
            assert all(a.ended_at is None for a in assigns)
            hist_count = verify_db.scalar(
                select(func.count(TicketStatusHistory.id)).where(
                    TicketStatusHistory.ticket_id.in_([out1.value.id, out2.value.id])
                )
            )
            assert hist_count == 4
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if t1.is_alive():
            t1.join(timeout=12.0)
        if t2.is_alive():
            t2.join(timeout=18.0)
        if not t1.is_alive():
            with suppress(Exception):
                session1.close()
        if not t2.is_alive():
            with suppress(Exception):
                session2.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_concurrent_manual_assignment_and_history_consistency(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify FOR UPDATE manual assignment rejects stale caller and preserves single active assignment."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="ManualConcur")
    setup_db = _open_verified_test_session(test_engine)
    try:
        # Disable agent_2 so initial creation deterministically assigns agent_1
        ag2_row = setup_db.get(User, fx["agent_2"].id)
        assert ag2_row is not None
        ag2_row.is_available_for_assignment = False
        setup_db.commit()

        ticket_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="Concurrent Manual Assign Target",
                description="Race two manual reassignments on version 1.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.HIGH,
            ),
            acting_user=fx["cust_a"],
        )
        assert ticket_dto.assigned_to_id == fx["agent_1"].id
        assert ticket_dto.version == 1
    finally:
        setup_db.close()

    session1 = _open_verified_test_session(test_engine)
    session2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}

    t1_holding = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()

    real_get_ticket_for_update = ticket_repository.get_by_id_for_update

    def _sync_ticket_lock(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
        if db is session1:
            row = real_get_ticket_for_update(db, tid, **kwargs)
            t1_holding.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            return row
        if db is session2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_ticket_for_update(db, tid, **kwargs)
        return real_get_ticket_for_update(db, tid, **kwargs)

    monkeypatch.setattr(
        "app.services.assignment_service.ticket_repository.get_by_id_for_update",
        _sync_ticket_lock,
    )

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _w1() -> None:
        try:
            out1.value = assignment_service.assign_ticket_manually(
                session1,
                ticket_dto.id,
                TicketAssignRequest(version=1, assigned_to_id=fx["agent_2"].id),
                acting_user=fx["lead"],
            )
        except BaseException as exc:  # noqa: BLE001
            out1.error = exc

    def _w2() -> None:
        try:
            out2.value = assignment_service.assign_ticket_manually(
                session2,
                ticket_dto.id,
                TicketAssignRequest(version=1, assigned_to_id=fx["agent_3"].id),
                acting_user=fx["admin"],
            )
        except BaseException as exc:  # noqa: BLE001
            out2.error = exc

    t1 = threading.Thread(target=_w1, name="assign-1")
    t2 = threading.Thread(target=_w2, name="assign-2")

    try:
        t1.start()
        assert t1_holding.wait(timeout=5.0)
        t2.start()
        assert t2_about_to_lock.wait(timeout=5.0)
        _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
        assert out2.value is None and out2.error is None

        release_t1.set()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        assert not t1.is_alive() and not t2.is_alive()

        assert out1.error is None
        assert out1.value.assigned_to_id == fx["agent_2"].id
        assert out1.value.version == 2
        assert isinstance(out2.error, ConflictError)
        assert out2.error.code == "STALE_VERSION"

        verify_db = _open_verified_test_session(test_engine)
        try:
            refreshed = verify_db.get(Ticket, ticket_dto.id)
            assert refreshed is not None
            assert refreshed.assigned_to_id == fx["agent_2"].id
            assert refreshed.version == 2

            assigns = ticket_assignment_repository.list_for_ticket(verify_db, ticket_dto.id)
            assert len(assigns) == 2
            assert assigns[0].assigned_to_id == fx["agent_1"].id and assigns[0].ended_at is not None
            assert assigns[1].assigned_to_id == fx["agent_2"].id and assigns[1].ended_at is None
            assert assigns[1].assignment_type == AssignmentType.MANUAL.value

            ag3_notifs = verify_db.scalar(
                select(func.count(Notification.id)).where(
                    Notification.ticket_id == ticket_dto.id,
                    Notification.recipient_user_id == fx["agent_3"].id,
                )
            )
            assert ag3_notifs == 0
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if t1.is_alive():
            t1.join(timeout=12.0)
        if t2.is_alive():
            t2.join(timeout=18.0)
        if not t1.is_alive():
            with suppress(Exception):
                session1.close()
        if not t2.is_alive():
            with suppress(Exception):
                session2.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_concurrent_ticket_updates_optimistic_locking(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify concurrent update_ticket vs update_ticket and transition vs update enforce 409."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="OccUpd")
    setup_db = _open_verified_test_session(test_engine)
    try:
        ticket_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="Initial Title",
                description="Initial description.",
                category=TicketCategory.TECHNICAL,
                priority=TicketPriority.MEDIUM,
            ),
            acting_user=fx["cust_a"],
        )
        assert ticket_dto.version == 1
    finally:
        setup_db.close()

    # Subtest A: Two concurrent update_ticket calls at version=1
    session1 = _open_verified_test_session(test_engine)
    session2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}
    t1_holding = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()
    real_get_for_update = ticket_repository.get_by_id_for_update

    def _sync_update_lock(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
        if db is session1:
            row = real_get_for_update(db, tid, **kwargs)
            t1_holding.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            return row
        if db is session2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_for_update(db, tid, **kwargs)
        return real_get_for_update(db, tid, **kwargs)

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _upd1() -> None:
        try:
            out1.value = ticket_service.update_ticket(
                session1,
                ticket_dto.id,
                TicketUpdateRequest(
                    version=1,
                    title="Urgent Winner Title",
                    priority=TicketPriority.URGENT,
                ),
                acting_user=fx["lead"],
            )
        except BaseException as exc:  # noqa: BLE001
            out1.error = exc

    def _upd2() -> None:
        try:
            out2.value = ticket_service.update_ticket(
                session2,
                ticket_dto.id,
                TicketUpdateRequest(
                    version=1,
                    title="Stale Loser Title",
                    priority=TicketPriority.LOW,
                ),
                acting_user=fx["admin"],
            )
        except BaseException as exc:  # noqa: BLE001
            out2.error = exc

    t1 = threading.Thread(target=_upd1, name="occ-upd-1")
    t2 = threading.Thread(target=_upd2, name="occ-upd-2")
    try:
        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.ticket_service.ticket_repository.get_by_id_for_update",
                _sync_update_lock,
            )
            t1.start()
            assert t1_holding.wait(timeout=5.0)
            t2.start()
            assert t2_about_to_lock.wait(timeout=5.0)
            _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
            assert out2.value is None and out2.error is None

            release_t1.set()
            t1.join(timeout=10.0)
            t2.join(timeout=10.0)
            assert not t1.is_alive() and not t2.is_alive()

        assert out1.error is None
        assert out1.value.version == 2
        assert out1.value.priority == TicketPriority.URGENT
        assert isinstance(out2.error, ConflictError)
        assert out2.error.code == "STALE_VERSION"

        # Subtest B: transition_ticket_status vs update_ticket race on version=2
        session3 = _open_verified_test_session(test_engine)
        session4 = _open_verified_test_session(test_engine)
        pid4_holder: dict[str, int] = {}
        t3_holding = threading.Event()
        release_t3 = threading.Event()
        t4_about_to_lock = threading.Event()

        def _sync_tr_vs_upd(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
            if db is session3:
                row = real_get_for_update(db, tid, **kwargs)
                t3_holding.set()
                if not release_t3.wait(timeout=10.0):
                    raise RuntimeError("Timed out waiting for release_t3.")
                return row
            if db is session4:
                db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
                pid4_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
                t4_about_to_lock.set()
                return real_get_for_update(db, tid, **kwargs)
            return real_get_for_update(db, tid, **kwargs)

        out3 = _WorkerOutcome()
        out4 = _WorkerOutcome()

        def _tr3() -> None:
            try:
                out3.value = ticket_service.transition_ticket_status(
                    session3,
                    ticket_dto.id,
                    TicketStatusTransitionRequest(version=2, status=TicketStatus.IN_PROGRESS),
                    acting_user=fx["lead"],
                )
            except BaseException as exc:  # noqa: BLE001
                out3.error = exc

        def _upd4() -> None:
            try:
                out4.value = ticket_service.update_ticket(
                    session4,
                    ticket_dto.id,
                    TicketUpdateRequest(version=2, title="Should Fail OCC"),
                    acting_user=fx["admin"],
                )
            except BaseException as exc:  # noqa: BLE001
                out4.error = exc

        t3 = threading.Thread(target=_tr3, name="occ-tr-3")
        t4 = threading.Thread(target=_upd4, name="occ-upd-4")
        try:
            with monkeypatch.context() as mp:
                mp.setattr(
                    "app.services.ticket_service.ticket_repository.get_by_id_for_update",
                    _sync_tr_vs_upd,
                )
                t3.start()
                assert t3_holding.wait(timeout=5.0)
                t4.start()
                assert t4_about_to_lock.wait(timeout=5.0)
                _wait_for_pg_lock(test_engine, pid4_holder["pid"], timeout_seconds=10.0)
                release_t3.set()
                t3.join(timeout=10.0)
                t4.join(timeout=10.0)
                assert not t3.is_alive() and not t4.is_alive()

            assert out3.error is None
            assert out3.value.status == TicketStatus.IN_PROGRESS
            assert out3.value.version == 3
            assert isinstance(out4.error, ConflictError)
            assert out4.error.code == "STALE_VERSION"
        finally:
            release_t3.set()
            if t3.is_alive():
                t3.join(timeout=12.0)
            if t4.is_alive():
                t4.join(timeout=18.0)
            if not t3.is_alive():
                with suppress(Exception):
                    session3.close()
            if not t4.is_alive():
                with suppress(Exception):
                    session4.close()

        verify_db = _open_verified_test_session(test_engine)
        try:
            refreshed = verify_db.get(Ticket, ticket_dto.id)
            assert refreshed is not None
            assert refreshed.title == "Urgent Winner Title"
            assert refreshed.priority == TicketPriority.URGENT.value
            assert refreshed.status == TicketStatus.IN_PROGRESS.value
            assert refreshed.version == 3
            assert refreshed.first_response_target_minutes == 60
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if t1.is_alive():
            t1.join(timeout=12.0)
        if t2.is_alive():
            t2.join(timeout=18.0)
        if not t1.is_alive():
            with suppress(Exception):
                session1.close()
        if not t2.is_alive():
            with suppress(Exception):
                session2.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_concurrent_notification_deduplication(test_engine: Engine) -> None:
    """Verify concurrent ON CONFLICT DO NOTHING inserts serialize and produce exactly 1 row."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="NotifDedup")
    setup_db = _open_verified_test_session(test_engine)
    try:
        ticket_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="Notif Dedup Ticket",
                description="Test concurrent notification deduplication.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
            ),
            acting_user=fx["cust_a"],
        )
        # Delete initial NEW_TICKET notification so concurrent test starts cleanly at 0 rows
        setup_db.execute(
            delete(Notification).where(
                Notification.ticket_id == ticket_dto.id,
                Notification.event_type == NotificationEventType.NEW_TICKET.value,
            )
        )
        setup_db.commit()
    finally:
        setup_db.close()

    session1 = _open_verified_test_session(test_engine)
    session2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}

    t1_inserted = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_insert = threading.Event()
    now = datetime.now(UTC)

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _w1() -> None:
        try:
            t_row = session1.get(Ticket, ticket_dto.id)
            assert t_row is not None
            res = notification_service.notify_new_ticket_in_tx(session1, t_row, now=now)
            t1_inserted.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            session1.commit()
            out1.value = res
        except BaseException as exc:  # noqa: BLE001
            session1.rollback()
            out1.error = exc

    def _w2() -> None:
        try:
            t_row = session2.get(Ticket, ticket_dto.id)
            assert t_row is not None
            session2.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(
                session2.execute(text("SELECT pg_backend_pid()")).scalar_one()
            )
            t2_about_to_insert.set()
            res = notification_service.notify_new_ticket_in_tx(session2, t_row, now=now)
            session2.commit()
            out2.value = res
        except BaseException as exc:  # noqa: BLE001
            session2.rollback()
            out2.error = exc

    t1 = threading.Thread(target=_w1, name="notif-1")
    t2 = threading.Thread(target=_w2, name="notif-2")
    try:
        t1.start()
        assert t1_inserted.wait(timeout=5.0)
        t2.start()
        assert t2_about_to_insert.wait(timeout=5.0)
        _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
        assert out2.value is None and out2.error is None

        release_t1.set()
        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        assert not t1.is_alive() and not t2.is_alive()

        assert out1.error is None and out1.value == [fx["lead"].id]
        assert out2.error is None and out2.value == []

        verify_db = _open_verified_test_session(test_engine)
        try:
            count = verify_db.scalar(
                select(func.count(Notification.id)).where(
                    Notification.ticket_id == ticket_dto.id,
                    Notification.event_type == NotificationEventType.NEW_TICKET.value,
                    Notification.recipient_user_id == fx["lead"].id,
                )
            )
            assert count == 1
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if t1.is_alive():
            t1.join(timeout=12.0)
        if t2.is_alive():
            t2.join(timeout=18.0)
        if not t1.is_alive():
            with suppress(Exception):
                session1.close()
        if not t2.is_alive():
            with suppress(Exception):
                session2.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_mid_operation_failure_rolls_back_atomically(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify mid-transaction exceptions roll back all flushed ticket, assignment, and RR writes."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="RollbackTx")

    # Part A: Failure during create_ticket after round-robin assignment flushed
    s_create = _open_verified_test_session(test_engine)
    try:
        def _boom_notify(*_args: Any, **_kwargs: Any) -> list[int]:
            raise RuntimeError("Injected failure after ticket and round-robin flush.")

        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.ticket_service.notification_service.notify_new_ticket_in_tx",
                _boom_notify,
            )
            with pytest.raises(RuntimeError, match="Injected failure"):
                ticket_service.create_ticket(
                    s_create,
                    CustomerTicketCreateRequest(
                        title="Should Roll Back Completely",
                        description="Must not leave ticket or RR pointer changes.",
                        category=TicketCategory.BUG,
                        priority=TicketPriority.HIGH,
                    ),
                    acting_user=fx["cust_a"],
                )
    finally:
        s_create.close()

    verify_db = _open_verified_test_session(test_engine)
    try:
        assert (
            verify_db.scalar(
                select(func.count(Ticket.id)).where(Ticket.company_id.in_(fx["company_ids"]))
            )
            == 0
        )
        rr = verify_db.get(RoundRobinState, 1)
        assert rr is not None and rr.last_assigned_agent_id is None
    finally:
        verify_db.close()

    # Part B: Seed an unassigned Resolved ticket, then fail mid-way through reopen_ticket
    setup_db = _open_verified_test_session(test_engine)
    try:
        for ag_id in (fx["agent_1"].id, fx["agent_2"].id):
            ag = setup_db.get(User, ag_id)
            assert ag is not None
            ag.is_available_for_assignment = False
        setup_db.commit()

        unassigned_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="Reopen Rollback Target",
                description="Must stay Resolved if reopen fails mid-tx.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.MEDIUM,
            ),
            acting_user=fx["cust_a"],
        )
        t_row = setup_db.get(Ticket, unassigned_dto.id)
        assert t_row is not None
        t_row.status = TicketStatus.RESOLVED.value
        t_row.resolved_at = datetime.now(UTC) - timedelta(hours=3)
        ag1 = setup_db.get(User, fx["agent_1"].id)
        assert ag1 is not None
        ag1.is_available_for_assignment = True
        setup_db.commit()
        pre_resolved_at = t_row.resolved_at
    finally:
        setup_db.close()

    s_reopen = _open_verified_test_session(test_engine)
    try:
        real_rr_assign = assignment_service.assign_ticket_round_robin_in_tx

        def _assign_then_fail(*args: Any, **kwargs: Any) -> int | None:
            real_rr_assign(*args, **kwargs)
            raise RuntimeError("Injected failure after reopen RR assignment flush.")

        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.ticket_service.assignment_service.assign_ticket_round_robin_in_tx",
                _assign_then_fail,
            )
            with pytest.raises(RuntimeError, match="Injected failure"):
                ticket_service.reopen_ticket(
                    s_reopen,
                    unassigned_dto.id,
                    TicketReopenRequest(version=1, reason="Reopen rollback check"),
                    acting_user=fx["cust_a"],
                )
    finally:
        s_reopen.close()

    verify_db2 = _open_verified_test_session(test_engine)
    try:
        persisted = verify_db2.get(Ticket, unassigned_dto.id)
        assert persisted is not None
        assert persisted.status == TicketStatus.RESOLVED.value
        assert persisted.version == 1
        assert persisted.assigned_to_id is None
        assert persisted.resolved_at == pre_resolved_at
        assert ticket_assignment_repository.list_for_ticket(verify_db2, unassigned_dto.id) == []
        hist = ticket_status_history_repository.list_for_ticket(verify_db2, unassigned_dto.id)
        assert len(hist) == 1 and hist[0].to_status == TicketStatus.NEW.value
    finally:
        verify_db2.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_concurrent_sla_pause_resume_and_duplicate_pause_prevention(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify concurrent double-pause, Customer-vs-Staff resume, and concurrent Customer resumes."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="SlaConcur")
    setup_db = _open_verified_test_session(test_engine)
    try:
        t_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="SLA Concurrency Ticket",
                description="Race pauses and resumes.",
                category=TicketCategory.TECHNICAL,
                priority=TicketPriority.HIGH,
            ),
            acting_user=fx["cust_a"],
        )
        owner = fx["agent_1"] if t_dto.assigned_to_id == fx["agent_1"].id else fx["agent_2"]
        s_ip = ticket_service.transition_ticket_status(
            setup_db,
            t_dto.id,
            TicketStatusTransitionRequest(version=1, status=TicketStatus.IN_PROGRESS),
            acting_user=owner,
        )
        assert s_ip.version == 2
    finally:
        setup_db.close()

    # (a) Concurrent double-pause at version=2
    s1 = _open_verified_test_session(test_engine)
    s2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}
    t1_holding = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()
    real_get_for_update = ticket_repository.get_by_id_for_update

    def _sync_pause_lock(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
        if db is s1:
            row = real_get_for_update(db, tid, **kwargs)
            t1_holding.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            return row
        if db is s2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_for_update(db, tid, **kwargs)
        return real_get_for_update(db, tid, **kwargs)

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _p1() -> None:
        try:
            out1.value = ticket_service.transition_ticket_status(
                s1,
                t_dto.id,
                TicketStatusTransitionRequest(version=2, status=TicketStatus.WAITING_ON_CUSTOMER),
                acting_user=owner,
            )
        except BaseException as exc:  # noqa: BLE001
            out1.error = exc

    def _p2() -> None:
        try:
            out2.value = ticket_service.transition_ticket_status(
                s2,
                t_dto.id,
                TicketStatusTransitionRequest(version=2, status=TicketStatus.WAITING_ON_CUSTOMER),
                acting_user=fx["lead"],
            )
        except BaseException as exc:  # noqa: BLE001
            out2.error = exc

    tp1 = threading.Thread(target=_p1, name="pause-1")
    tp2 = threading.Thread(target=_p2, name="pause-2")
    try:
        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.ticket_service.ticket_repository.get_by_id_for_update",
                _sync_pause_lock,
            )
            tp1.start()
            assert t1_holding.wait(timeout=5.0)
            tp2.start()
            assert t2_about_to_lock.wait(timeout=5.0)
            _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
            release_t1.set()
            tp1.join(timeout=10.0)
            tp2.join(timeout=10.0)
            assert not tp1.is_alive() and not tp2.is_alive()

        assert out1.error is None and out1.value.version == 3
        assert isinstance(out2.error, ConflictError) and out2.error.code == "STALE_VERSION"
    finally:
        release_t1.set()
        if tp1.is_alive():
            tp1.join(timeout=12.0)
        if tp2.is_alive():
            tp2.join(timeout=18.0)
        if not tp1.is_alive():
            with suppress(Exception):
                s1.close()
        if not tp2.is_alive():
            with suppress(Exception):
                s2.close()

    # Backdate active pause 5 minutes for measurable duration on resume
    setup_db2 = _open_verified_test_session(test_engine)
    try:
        p_row = ticket_sla_pause_repository.get_active_for_ticket(setup_db2, t_dto.id)
        t_row = setup_db2.get(Ticket, t_dto.id)
        assert p_row is not None and t_row is not None
        p_row.paused_at = p_row.paused_at - timedelta(minutes=5)
        t_row.sla_paused_at = p_row.paused_at
        setup_db2.commit()
    finally:
        setup_db2.close()

    # (b) Concurrent SLA resume: Customer add_comment vs Staff transition(IN_PROGRESS, version=3)
    s3 = _open_verified_test_session(test_engine)
    s4 = _open_verified_test_session(test_engine)
    pid4_holder: dict[str, int] = {}
    t3_holding = threading.Event()
    release_t3 = threading.Event()
    t4_about_to_lock = threading.Event()

    def _sync_resume_lock(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
        if db is s3:
            row = real_get_for_update(db, tid, **kwargs)
            t3_holding.set()
            if not release_t3.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t3.")
            return row
        if db is s4:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid4_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t4_about_to_lock.set()
            return real_get_for_update(db, tid, **kwargs)
        return real_get_for_update(db, tid, **kwargs)

    out3 = _WorkerOutcome()
    out4 = _WorkerOutcome()

    def _r_cust() -> None:
        try:
            out3.value = comment_service.add_comment(
                s3,
                t_dto.id,
                CustomerCommentCreateRequest(body="Customer concurrent resume reply"),
                acting_user=fx["cust_a"],
            )
        except BaseException as exc:  # noqa: BLE001
            out3.error = exc

    def _r_staff() -> None:
        try:
            out4.value = ticket_service.transition_ticket_status(
                s4,
                t_dto.id,
                TicketStatusTransitionRequest(version=3, status=TicketStatus.IN_PROGRESS),
                acting_user=owner,
            )
        except BaseException as exc:  # noqa: BLE001
            out4.error = exc

    tr3 = threading.Thread(target=_r_cust, name="resume-cust")
    tr4 = threading.Thread(target=_r_staff, name="resume-staff")
    try:
        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.comment_service.ticket_repository.get_by_id_for_update",
                _sync_resume_lock,
            )
            mp.setattr(
                "app.services.ticket_service.ticket_repository.get_by_id_for_update",
                _sync_resume_lock,
            )
            tr3.start()
            assert t3_holding.wait(timeout=5.0)
            tr4.start()
            assert t4_about_to_lock.wait(timeout=5.0)
            _wait_for_pg_lock(test_engine, pid4_holder["pid"], timeout_seconds=10.0)
            assert out4.value is None and out4.error is None

            release_t3.set()
            tr3.join(timeout=10.0)
            tr4.join(timeout=10.0)
            assert not tr3.is_alive() and not tr4.is_alive()

        assert out3.error is None
        assert isinstance(out4.error, ConflictError) and out4.error.code == "STALE_VERSION"

        verify_db = _open_verified_test_session(test_engine)
        try:
            t_after = verify_db.get(Ticket, t_dto.id)
            assert t_after is not None
            assert t_after.status == TicketStatus.IN_PROGRESS.value
            assert t_after.sla_paused_at is None
            assert t_after.version == 4

            pauses = ticket_sla_pause_repository.list_for_ticket(verify_db, t_dto.id)
            assert len(pauses) == 1
            assert pauses[0].resumed_at is not None
            assert pauses[0].duration_seconds is not None and pauses[0].duration_seconds >= 300
            assert t_after.waiting_paused_seconds == pauses[0].duration_seconds

            resume_hist = [
                h
                for h in ticket_status_history_repository.list_for_ticket(verify_db, t_dto.id)
                if h.from_status == TicketStatus.WAITING_ON_CUSTOMER.value
            ]
            assert len(resume_hist) == 1
            assert resume_hist[0].change_source == StatusChangeSource.SYSTEM_CUSTOMER_REPLY.value

            reply_notifs = verify_db.scalar(
                select(func.count(Notification.id)).where(
                    Notification.ticket_id == t_dto.id,
                    Notification.event_type == NotificationEventType.TICKET_REPLY.value,
                )
            )
            assert reply_notifs == 1
        finally:
            verify_db.close()
    finally:
        release_t3.set()
        if tr3.is_alive():
            tr3.join(timeout=12.0)
        if tr4.is_alive():
            tr4.join(timeout=18.0)
        if not tr3.is_alive():
            with suppress(Exception):
                s3.close()
        if not tr4.is_alive():
            with suppress(Exception):
                s4.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )


def test_concurrent_auto_close_reopen_and_company_deactivation_isolation(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify concurrent expired reopen races and both company-deactivation orderings."""
    fx = _seed_committed_ticket_actor_pool(test_engine, prefix="AutoCloseDeact")
    setup_db = _open_verified_test_session(test_engine)
    try:
        t_dto = ticket_service.create_ticket(
            setup_db,
            CustomerTicketCreateRequest(
                title="Expired Concurrent Reopen",
                description="Resolved 8 days ago.",
                category=TicketCategory.BUG,
                priority=TicketPriority.HIGH,
            ),
            acting_user=fx["cust_a"],
        )
        t_row = setup_db.get(Ticket, t_dto.id)
        assert t_row is not None
        t_row.status = TicketStatus.RESOLVED.value
        t_row.resolved_at = datetime.now(UTC) - timedelta(days=8)
        setup_db.commit()
    finally:
        setup_db.close()

    # (a) Concurrent expired reopen vs reopen
    s1 = _open_verified_test_session(test_engine)
    s2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}
    t1_holding = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()
    real_get_for_update = ticket_repository.get_by_id_for_update

    def _sync_reopen_lock(db: Session, tid: int, **kwargs: Any) -> Ticket | None:
        if db is s1:
            row = real_get_for_update(db, tid, **kwargs)
            t1_holding.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1.")
            return row
        if db is s2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_for_update(db, tid, **kwargs)
        return real_get_for_update(db, tid, **kwargs)

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _reopen1() -> None:
        try:
            out1.value = ticket_service.reopen_ticket(
                s1,
                t_dto.id,
                TicketReopenRequest(version=1, reason="First expired attempt"),
                acting_user=fx["cust_a"],
            )
        except BaseException as exc:  # noqa: BLE001
            out1.error = exc

    def _reopen2() -> None:
        try:
            out2.value = ticket_service.reopen_ticket(
                s2,
                t_dto.id,
                TicketReopenRequest(version=1, reason="Second expired attempt"),
                acting_user=fx["lead"],
            )
        except BaseException as exc:  # noqa: BLE001
            out2.error = exc

    tr1 = threading.Thread(target=_reopen1, name="reopen-exp-1")
    tr2 = threading.Thread(target=_reopen2, name="reopen-exp-2")
    try:
        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.ticket_service.ticket_repository.get_by_id_for_update",
                _sync_reopen_lock,
            )
            tr1.start()
            assert t1_holding.wait(timeout=5.0)
            tr2.start()
            assert t2_about_to_lock.wait(timeout=5.0)
            _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
            release_t1.set()
            tr1.join(timeout=10.0)
            tr2.join(timeout=10.0)
            assert not tr1.is_alive() and not tr2.is_alive()

        assert isinstance(out1.error, BusinessRuleError)
        assert out1.error.code == "REOPEN_WINDOW_EXPIRED"
        assert isinstance(out2.error, BusinessRuleError)
        assert out2.error.code == "INVALID_TICKET_STATUS"

        verify_db = _open_verified_test_session(test_engine)
        try:
            t_closed = verify_db.get(Ticket, t_dto.id)
            assert t_closed is not None
            assert t_closed.status == TicketStatus.CLOSED.value
            assert t_closed.version == 2
            auto_hist = [
                h
                for h in ticket_status_history_repository.list_for_ticket(verify_db, t_dto.id)
                if h.change_source == StatusChangeSource.SYSTEM_AUTO_CLOSE.value
            ]
            assert len(auto_hist) == 1
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if tr1.is_alive():
            tr1.join(timeout=12.0)
        if tr2.is_alive():
            tr2.join(timeout=18.0)
        if not tr1.is_alive():
            with suppress(Exception):
                s1.close()
        if not tr2.is_alive():
            with suppress(Exception):
                s2.close()

    # (b) Company deactivation isolation — BOTH orderings
    # Setup an Open ticket for Alpha so add_comment can also be tested
    setup_db3 = _open_verified_test_session(test_engine)
    try:
        open_t = ticket_service.create_ticket(
            setup_db3,
            CustomerTicketCreateRequest(
                title="Company Deactivation Isolation Ticket",
                description="Test comment & creation visibility on deactivation.",
                category=TicketCategory.GENERAL,
                priority=TicketPriority.LOW,
            ),
            acting_user=fx["cust_a"],
        )
    finally:
        setup_db3.close()

    # Ordering 1: Deactivation commits BEFORE Customer session reads Company
    s_deact = _open_verified_test_session(test_engine)
    s_cust = _open_verified_test_session(test_engine)
    try:
        company_service.update_company(
            s_deact, fx["co_a"].id, CompanyUpdateRequest(is_active=False)
        )
        with pytest.raises(ForbiddenError) as exc_create_inact:
            ticket_service.create_ticket(
                s_cust,
                CustomerTicketCreateRequest(
                    title="Post-Deactivation Ticket",
                    description="Should fail with INACTIVE_COMPANY.",
                    category=TicketCategory.GENERAL,
                    priority=TicketPriority.LOW,
                ),
                acting_user=fx["cust_a"],
            )
        assert exc_create_inact.value.code == "INACTIVE_COMPANY"

        with pytest.raises(ForbiddenError) as exc_cmt_inact:
            comment_service.add_comment(
                s_cust,
                open_t.id,
                CustomerCommentCreateRequest(body="Post-deactivation comment"),
                acting_user=fx["cust_a"],
            )
        assert exc_cmt_inact.value.code == "INACTIVE_COMPANY"
    finally:
        s_deact.close()
        s_cust.close()

    # Ordering 2: Reactivate Company A, then race update_company(is_active=False) holding
    # companies FOR UPDATE uncommitted against create_ticket reading is_active=True before FK lock
    react_db = _open_verified_test_session(test_engine)
    try:
        company_service.update_company(
            react_db, fx["co_a"].id, CompanyUpdateRequest(is_active=True)
        )
    finally:
        react_db.close()

    s_lock_co = _open_verified_test_session(test_engine)
    s_race_create = _open_verified_test_session(test_engine)
    pid_create_holder: dict[str, int] = {}
    co_locked = threading.Event()
    release_co = threading.Event()
    create_about_to_insert = threading.Event()

    real_co_for_update = company_repository.get_by_id_for_update
    real_ticket_create = ticket_repository.create

    def _sync_co_lock(db: Session, cid: int) -> Company | None:
        if db is s_lock_co:
            row = real_co_for_update(db, cid)
            co_locked.set()
            if not release_co.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_co.")
            return row
        return real_co_for_update(db, cid)

    def _sync_ticket_insert(db: Session, **kwargs: Any) -> Ticket:
        if db is s_race_create:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid_create_holder["pid"] = int(
                db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            )
            create_about_to_insert.set()
        return real_ticket_create(db, **kwargs)

    out_co = _WorkerOutcome()
    out_create = _WorkerOutcome()

    def _run_deact() -> None:
        try:
            out_co.value = company_service.update_company(
                s_lock_co, fx["co_a"].id, CompanyUpdateRequest(is_active=False)
            )
        except BaseException as exc:  # noqa: BLE001
            out_co.error = exc

    def _run_race_create() -> None:
        try:
            out_create.value = ticket_service.create_ticket(
                s_race_create,
                CustomerTicketCreateRequest(
                    title="FK Key-Share Race Ticket",
                    description="Reads active Company before update_company commits.",
                    category=TicketCategory.GENERAL,
                    priority=TicketPriority.LOW,
                ),
                acting_user=fx["cust_a"],
            )
        except BaseException as exc:  # noqa: BLE001
            out_create.error = exc

    tc1 = threading.Thread(target=_run_deact, name="deact-co")
    tc2 = threading.Thread(target=_run_race_create, name="race-create")
    try:
        with monkeypatch.context() as mp:
            mp.setattr(
                "app.services.company_service.company_repository.get_by_id_for_update",
                _sync_co_lock,
            )
            mp.setattr(
                "app.services.ticket_service.ticket_repository.create",
                _sync_ticket_insert,
            )
            tc1.start()
            assert co_locked.wait(timeout=5.0)
            tc2.start()
            assert create_about_to_insert.wait(timeout=5.0)
            # INSERT INTO tickets acquires FK FOR KEY SHARE on companies and blocks on FOR UPDATE
            _wait_for_pg_lock(
                test_engine, pid_create_holder["pid"], timeout_seconds=10.0
            )
            assert out_create.value is None and out_create.error is None

            release_co.set()
            tc1.join(timeout=10.0)
            tc2.join(timeout=10.0)
            assert not tc1.is_alive() and not tc2.is_alive()

        assert out_co.error is None and out_co.value.is_active is False
        # Under READ COMMITTED without Company FOR UPDATE on read, the FK insert completes
        # once update_company commits, while any subsequent request sees is_active=False -> 403.
        assert out_create.error is None

        s_after = _open_verified_test_session(test_engine)
        try:
            with pytest.raises(ForbiddenError) as exc_post_race:
                ticket_service.create_ticket(
                    s_after,
                    CustomerTicketCreateRequest(
                        title="Post-Race Blocked",
                        description="Must immediately see committed inactive company.",
                        category=TicketCategory.GENERAL,
                        priority=TicketPriority.LOW,
                    ),
                    acting_user=fx["cust_a"],
                )
            assert exc_post_race.value.code == "INACTIVE_COMPANY"
        finally:
            s_after.close()
    finally:
        release_co.set()
        if tc1.is_alive():
            tc1.join(timeout=12.0)
        if tc2.is_alive():
            tc2.join(timeout=18.0)
        if not tc1.is_alive():
            with suppress(Exception):
                s_lock_co.close()
        if not tc2.is_alive():
            with suppress(Exception):
                s_race_create.close()
        _cleanup_ticket_concurrency_tree(
            test_engine,
            company_ids=fx["company_ids"],
            user_ids=fx["user_ids"],
        )
