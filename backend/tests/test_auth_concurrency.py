"""Deterministic PostgreSQL concurrency and security edge-case tests on nectardesk_test_db."""

from __future__ import annotations

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
import threading
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.core.exceptions import BadRequestError, ConflictError
from app.core.security import create_access_token, hash_invitation_code, hash_password
from app.main import app
from app.models import Company, CompanyInvitation, Contact, User, UserRole
from app.repositories import invitation_repository, user_repository
from app.schemas.auth import RegisterCustomerRequest
from app.services import auth_service

EXPECTED_TEST_DB_NAME = "nectardesk_test_db"
TEST_SECRET_KEY = "concurrency-test-jwt-secret-key-at-least-48-chars-001"
TEST_INVITATION_PEPPER = "concurrency-test-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


@dataclass
class _WorkerOutcome:
    """Explicit result/exception container for worker-thread execution."""

    value: Any = None
    error: BaseException | None = None


def _patch_concurrency_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolate security, service, and app settings from root .env during concurrency tests."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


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
        # Clear the read transaction before subsequent FOR UPDATE / DML work.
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


def _cleanup_company_tree(
    test_engine: Engine,
    *,
    company_ids: list[int],
    emails: list[str],
) -> None:
    """Delete committed concurrency test records in FK-safe order and assert zero remain."""
    normalized_emails = [e.strip().lower() for e in emails]
    cleanup_db = _open_verified_test_session(test_engine)
    try:
        if company_ids or normalized_emails:
            # 1. Contacts first (composite FK to users and RESTRICT FK to companies)
            if company_ids:
                cleanup_db.execute(
                    delete(Contact).where(Contact.company_id.in_(company_ids))
                )
            if normalized_emails:
                cleanup_db.execute(
                    delete(Contact).where(func.lower(Contact.email).in_(normalized_emails))
                )

            # 2. Users second (RESTRICT FK to companies)
            if company_ids:
                cleanup_db.execute(delete(User).where(User.company_id.in_(company_ids)))
            if normalized_emails:
                cleanup_db.execute(
                    delete(User).where(func.lower(User.email).in_(normalized_emails))
                )

            # 3. Invitations third
            if company_ids:
                cleanup_db.execute(
                    delete(CompanyInvitation).where(
                        CompanyInvitation.company_id.in_(company_ids)
                    )
                )

            # 4. Companies fourth
            if company_ids:
                cleanup_db.execute(delete(Company).where(Company.id.in_(company_ids)))

            cleanup_db.commit()

        # Verify zero leftover rows remain in nectardesk_test_db
        if company_ids:
            assert (
                cleanup_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(User.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                cleanup_db.scalar(
                    select(func.count(CompanyInvitation.id)).where(
                        CompanyInvitation.company_id.in_(company_ids)
                    )
                )
                == 0
            )
            assert (
                cleanup_db.scalar(
                    select(func.count(Company.id)).where(Company.id.in_(company_ids))
                )
                == 0
            )
        if normalized_emails:
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(
                        func.lower(User.email).in_(normalized_emails)
                    )
                )
                == 0
            )
    finally:
        cleanup_db.close()


def test_for_update_lock_serializes_one_time_invitation_deterministically(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify SELECT FOR UPDATE locks the invitation row and blocks Thread 2 until commit."""
    _patch_concurrency_settings(monkeypatch)
    company_ids: list[int] = []
    emails = ["lock1@concurrent.com", "lock2@concurrent.com"]

    setup_db = _open_verified_test_session(test_engine)
    try:
        company = Company(name="Concurrent Lock Co", is_active=True)
        setup_db.add(company)
        setup_db.flush()
        company_ids.append(company.id)

        invitation = CompanyInvitation(
            company_id=company.id,
            code_hash=hash_invitation_code("LOCK-ONE-2026"),
            label="Deterministic One-Time Lock Test",
            max_uses=1,
            is_active=True,
        )
        setup_db.add(invitation)
        setup_db.commit()
        invitation_id = invitation.id
    finally:
        setup_db.close()

    session1 = _open_verified_test_session(test_engine)
    session2 = _open_verified_test_session(test_engine)
    pid2_holder: dict[str, int] = {}

    t1_holding_lock = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()

    real_get_for_update = invitation_repository.get_by_code_hash_for_update

    def _synchronized_get_for_update(
        db: Session,
        code_hash: str,
    ) -> CompanyInvitation | None:
        if db is session1:
            locked = real_get_for_update(db, code_hash)
            t1_holding_lock.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1 event.")
            return locked
        if db is session2:
            # Bound PostgreSQL lock wait and capture PID inside session2's active transaction
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(db.execute(text("SELECT pg_backend_pid()")).scalar_one())
            t2_about_to_lock.set()
            return real_get_for_update(db, code_hash)
        return real_get_for_update(db, code_hash)

    monkeypatch.setattr(
        "app.services.auth_service.invitation_repository.get_by_code_hash_for_update",
        _synchronized_get_for_update,
    )

    outcome1 = _WorkerOutcome()
    outcome2 = _WorkerOutcome()

    def _worker1() -> None:
        try:
            outcome1.value = auth_service.register_customer(
                session1,
                RegisterCustomerRequest(
                    full_name="Lock Winner",
                    email=emails[0],
                    password="ValidLockPassword!1",
                    invitation_code="LOCK-ONE-2026",
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            outcome1.error = exc

    def _worker2() -> None:
        try:
            outcome2.value = auth_service.register_customer(
                session2,
                RegisterCustomerRequest(
                    full_name="Lock Waiter",
                    email=emails[1],
                    password="ValidLockPassword!2",
                    invitation_code="LOCK-ONE-2026",
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            outcome2.error = exc

    t1 = threading.Thread(target=_worker1, name="lock-worker-1")
    t2 = threading.Thread(target=_worker2, name="lock-worker-2")

    try:
        t1.start()
        assert t1_holding_lock.wait(timeout=5.0), "Thread 1 never acquired FOR UPDATE lock."

        t2.start()
        assert t2_about_to_lock.wait(timeout=5.0), "Thread 2 did not reach FOR UPDATE lock."
        pid2 = pid2_holder["pid"]

        # Verify PostgreSQL reports Thread 2's exact pinned PID waiting on a Lock
        _wait_for_pg_lock(test_engine, pid2, timeout_seconds=10.0)
        assert outcome2.value is None and outcome2.error is None

        # Release Thread 1 to commit and wake Thread 2
        release_t1.set()

        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        assert not t1.is_alive(), "Thread 1 failed to exit cleanly."
        assert not t2.is_alive(), "Thread 2 failed to exit cleanly."

        assert outcome1.error is None, f"Unexpected Thread 1 error: {outcome1.error!r}"
        assert outcome1.value is not None
        assert outcome1.value.user.email == emails[0]

        assert isinstance(outcome2.error, BadRequestError), (
            f"Expected Thread 2 BadRequestError, got value={outcome2.value!r} err={outcome2.error!r}"
        )
        assert outcome2.error.status_code == 400
        assert outcome2.error.code == "INVALID_INVITATION"

        verify_db = _open_verified_test_session(test_engine)
        try:
            refreshed_inv = verify_db.get(CompanyInvitation, invitation_id)
            assert refreshed_inv is not None
            assert refreshed_inv.used_count == 1
            assert (
                verify_db.scalar(
                    select(func.count(User.id)).where(User.company_id.in_(company_ids))
                )
                == 1
            )
            assert (
                verify_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 1
            )
        finally:
            verify_db.close()
    finally:
        release_t1.set()
        if t1.is_alive():
            t1.join(timeout=12.0)
        if t2.is_alive():
            t2.join(timeout=18.0)

        t1_alive = t1.is_alive()
        t2_alive = t2.is_alive()

        # Never close a SQLAlchemy session while its worker thread is still using it
        if not t1_alive:
            with suppress(Exception):
                session1.close()
        if not t2_alive:
            with suppress(Exception):
                session2.close()

        _cleanup_company_tree(test_engine, company_ids=company_ids, emails=emails)
        assert not t1_alive, "Thread 1 remained alive during cleanup."
        assert not t2_alive, "Thread 2 remained alive during cleanup."


def test_http_parallel_one_time_invitation_barrier_race(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify two simultaneous POST /api/v1/auth/register calls consume max_uses=1 only once."""
    _patch_concurrency_settings(monkeypatch)
    company_ids: list[int] = []
    emails = ["http1@barrier.com", "http2@barrier.com"]

    setup_db = _open_verified_test_session(test_engine)
    try:
        company = Company(name="HTTP Barrier Co", is_active=True)
        setup_db.add(company)
        setup_db.flush()
        company_ids.append(company.id)

        inv = CompanyInvitation(
            company_id=company.id,
            code_hash=hash_invitation_code("HTTP-ONE-2026"),
            label="HTTP Barrier Invite",
            max_uses=1,
            is_active=True,
        )
        setup_db.add(inv)
        setup_db.commit()
        inv_id = inv.id
    finally:
        setup_db.close()

    def _override_get_db() -> Generator[Session, None, None]:
        req_session = _open_verified_test_session(test_engine)
        try:
            yield req_session
        finally:
            req_session.close()

    app.dependency_overrides[get_db] = _override_get_db
    barrier = threading.Barrier(2, timeout=10.0)

    def _send_register(idx: int) -> tuple[int, dict[str, Any]]:
        try:
            with TestClient(app) as client:
                barrier.wait()
                res = client.post(
                    "/api/v1/auth/register",
                    json={
                        "full_name": f"HTTP Racer {idx}",
                        "email": emails[idx],
                        "password": "BarrierPassword!1",
                        "invitation_code": "HTTP-ONE-2026",
                    },
                )
                return res.status_code, res.json()
        except BaseException:
            barrier.abort()
            raise

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f0 = pool.submit(_send_register, 0)
            f1 = pool.submit(_send_register, 1)
            results = [f0.result(timeout=15.0), f1.result(timeout=15.0)]

        statuses = sorted(status_code for status_code, _ in results)
        assert statuses == [201, 400]

        for status_code, body in results:
            if status_code == 201:
                assert body["user"]["role"] == UserRole.CUSTOMER.value
                assert body["user"]["company_id"] == company_ids[0]
            else:
                assert body["error"]["code"] == "INVALID_INVITATION"

        verify_db = _open_verified_test_session(test_engine)
        try:
            refreshed_inv = verify_db.get(CompanyInvitation, inv_id)
            assert refreshed_inv is not None
            assert refreshed_inv.used_count == 1
            assert (
                verify_db.scalar(
                    select(func.count(User.id)).where(User.company_id.in_(company_ids))
                )
                == 1
            )
            assert (
                verify_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 1
            )
        finally:
            verify_db.close()
    finally:
        barrier.abort()
        app.dependency_overrides.clear()
        _cleanup_company_tree(test_engine, company_ids=company_ids, emails=emails)


def test_concurrent_duplicate_email_across_two_invitations_rolls_back_usage(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify two concurrent registrations with the same email map uq_users_email_lower to 409 and roll back used_count."""
    _patch_concurrency_settings(monkeypatch)
    company_ids: list[int] = []
    emails = ["same.email@dup.com", "SAME.EMAIL@DUP.COM"]

    setup_db = _open_verified_test_session(test_engine)
    try:
        company = Company(name="Dup Race Co", is_active=True)
        setup_db.add(company)
        setup_db.flush()
        company_ids.append(company.id)

        inv_a = CompanyInvitation(
            company_id=company.id,
            code_hash=hash_invitation_code("RACE-CODE-A"),
            label="Invite A",
            max_uses=5,
            is_active=True,
        )
        inv_b = CompanyInvitation(
            company_id=company.id,
            code_hash=hash_invitation_code("RACE-CODE-B"),
            label="Invite B",
            max_uses=5,
            is_active=True,
        )
        setup_db.add_all([inv_a, inv_b])
        setup_db.commit()
        inv_a_id, inv_b_id = inv_a.id, inv_b.id
    finally:
        setup_db.close()

    session_a = _open_verified_test_session(test_engine)
    session_b = _open_verified_test_session(test_engine)

    # Synchronize both threads directly after pre-insert duplicate check returns None
    email_check_barrier = threading.Barrier(2, timeout=10.0)
    real_get_by_email_ci = user_repository.get_by_email_ci

    def _barrier_get_by_email_ci(db: Session, email: str) -> User | None:
        existing = real_get_by_email_ci(db, email)
        if db in (session_a, session_b):
            email_check_barrier.wait()
        return existing

    monkeypatch.setattr(
        "app.services.auth_service.user_repository.get_by_email_ci",
        _barrier_get_by_email_ci,
    )

    outcome_a = _WorkerOutcome()
    outcome_b = _WorkerOutcome()

    def _run_dup(target_session: Session, code: str, email_val: str, out: _WorkerOutcome) -> None:
        try:
            out.value = auth_service.register_customer(
                target_session,
                RegisterCustomerRequest(
                    full_name="Concurrent Dup",
                    email=email_val,
                    password="DupRacePassword!1",
                    invitation_code=code,
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            email_check_barrier.abort()
            out.error = exc

    t_a = threading.Thread(
        target=_run_dup,
        args=(session_a, "RACE-CODE-A", emails[0], outcome_a),
        name="dup-worker-a",
    )
    t_b = threading.Thread(
        target=_run_dup,
        args=(session_b, "RACE-CODE-B", emails[1], outcome_b),
        name="dup-worker-b",
    )

    try:
        t_a.start()
        t_b.start()
        t_a.join(timeout=15.0)
        t_b.join(timeout=15.0)
        assert not t_a.is_alive(), "Duplicate-email worker A hung."
        assert not t_b.is_alive(), "Duplicate-email worker B hung."

        outcomes = [outcome_a, outcome_b]
        successes = [o for o in outcomes if o.error is None]
        conflicts = [o for o in outcomes if isinstance(o.error, ConflictError)]
        others = [o for o in outcomes if o not in successes and o not in conflicts]

        assert not others, f"Unexpected worker error(s): {[o.error for o in others]!r}"
        assert len(successes) == 1
        assert len(conflicts) == 1
        assert conflicts[0].error is not None
        assert conflicts[0].error.status_code == 409

        verify_db = _open_verified_test_session(test_engine)
        try:
            refreshed_a = verify_db.get(CompanyInvitation, inv_a_id)
            refreshed_b = verify_db.get(CompanyInvitation, inv_b_id)
            assert refreshed_a is not None and refreshed_b is not None
            assert sorted([refreshed_a.used_count, refreshed_b.used_count]) == [0, 1]
            assert (
                verify_db.scalar(
                    select(func.count(User.id)).where(User.company_id.in_(company_ids))
                )
                == 1
            )
            assert (
                verify_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 1
            )
        finally:
            verify_db.close()
    finally:
        email_check_barrier.abort()
        if t_a.is_alive():
            t_a.join(timeout=5.0)
        if t_b.is_alive():
            t_b.join(timeout=5.0)
        with suppress(Exception):
            session_a.close()
        with suppress(Exception):
            session_b.close()
        _cleanup_company_tree(test_engine, company_ids=company_ids, emails=emails)


def test_auth_security_edge_cases_and_oversized_password_guard(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify lowercase Bearer, blank Bearer, extra login fields, deleted-user rejection, and oversized password short-circuit."""
    _patch_concurrency_settings(monkeypatch)

    company = Company(name="Edge Auth Co", is_active=True)
    db_session.add(company)
    db_session.flush()
    user = user_repository.create(
        db_session,
        company_id=company.id,
        full_name="Edge Customer",
        email="edge@auth.com",
        password_hash=hash_password("EdgePass!123"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    db_session.commit()

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db

    # Spy on password hashing and verification to ensure oversized passwords never reach Argon2
    hash_calls: list[str] = []
    verify_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "app.services.auth_service.hash_password",
        lambda pw: hash_calls.append(pw) or hash_password(pw),
    )
    monkeypatch.setattr(
        "app.services.auth_service.verify_password",
        lambda pw, h: verify_calls.append((pw, h)) or False,
    )

    token = create_access_token(
        user_id=user.id,
        role=UserRole.CUSTOMER,
        company_id=company.id,
    )

    try:
        with TestClient(app) as client:
            # 1. Lowercase 'bearer' scheme is accepted per RFC 6750
            ok_res = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"bearer {token}"},
            )
            assert ok_res.status_code == 200
            assert ok_res.json()["id"] == user.id

            # 2. Blank Bearer token is rejected with 401 and WWW-Authenticate header
            blank_res = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": "Bearer    "},
            )
            assert blank_res.status_code == 401
            assert blank_res.headers.get("www-authenticate") == "Bearer"

            # 3. Oversized password (>128 chars) fails Pydantic 422 before Argon2 is ever called
            oversized_pw = "X" * 129
            reg_big = client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Big Pass",
                    "email": "big@auth.com",
                    "password": oversized_pw,
                    "invitation_code": "ANY-CODE",
                },
            )
            assert reg_big.status_code == 422
            assert reg_big.json()["error"]["code"] == "VALIDATION_ERROR"

            login_big = client.post(
                "/api/v1/auth/login",
                json={"email": "edge@auth.com", "password": oversized_pw},
            )
            assert login_big.status_code == 422
            assert login_big.json()["error"]["code"] == "VALIDATION_ERROR"
            assert hash_calls == []
            assert verify_calls == []

            # 4. Extra fields on login are rejected with 422 (extra="forbid")
            extra_login = client.post(
                "/api/v1/auth/login",
                json={
                    "email": "edge@auth.com",
                    "password": "EdgePass!123",
                    "role": "Admin",
                },
            )
            assert extra_login.status_code == 422

            # 5. Deleted user holding valid unexpired JWT is immediately rejected with 401
            db_session.delete(user)
            db_session.commit()
            deleted_res = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert deleted_res.status_code == 401
            assert deleted_res.headers.get("www-authenticate") == "Bearer"
    finally:
        app.dependency_overrides.clear()
