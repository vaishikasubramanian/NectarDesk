"""Service-layer tests for Module 3 Stage 3.2 (company, user, and invitation services)."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import threading
import time
from typing import Any

from pydantic import ValidationError
import pytest
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    BadRequestError,
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.security import hash_invitation_code, hash_password, verify_password
from app.models import Company, CompanyInvitation, Contact, User, UserRole
from app.repositories import invitation_repository, user_repository
from app.schemas.auth import LoginRequest, RegisterCustomerRequest
from app.schemas.company import CompanyCreateRequest, CompanyUpdateRequest
from app.schemas.invitation import InvitationCreateRequest
from app.schemas.user import (
    AgentAvailabilityUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services import (
    auth_service,
    company_service,
    invitation_service,
    user_service,
)

EXPECTED_TEST_DB_NAME = "nectardesk_test_db"
TEST_SECRET_KEY = "mgmt-service-jwt-secret-key-at-least-48-chars-001"
TEST_INVITATION_PEPPER = "mgmt-service-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


@dataclass
class _WorkerOutcome:
    value: Any = None
    error: BaseException | None = None


def _patch_mgmt_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolate security and auth settings from root .env during management tests."""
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
    return cfg


def _seed_admin(db: Session, *, email: str = "admin@mgmt.com") -> User:
    """Create and savepoint-commit an active Admin user."""
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Root Admin",
        email=email,
        password_hash=hash_password("AdminPass!123"),
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    db.commit()
    return admin


def _open_verified_session(test_engine: Engine) -> Session:
    """Open an independent Session bound to test_engine verified on nectardesk_test_db."""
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
                f"Refusing session on '{db_name}'; expected '{EXPECTED_TEST_DB_NAME}'."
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
    """Poll pg_stat_activity until blocked_pid enters wait_event_type='Lock'."""
    deadline = time.monotonic() + timeout_seconds
    last_observed: tuple[Any, Any, Any] | None = None

    observer = _open_verified_session(test_engine)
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


def test_company_service_crud_search_escaping_and_deactivation(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify company CRUD, CI uniqueness, wildcard search escaping, and deactivation impact."""
    _patch_mgmt_settings(monkeypatch)

    c1 = company_service.create_company(
        db_session,
        CompanyCreateRequest(
            name="  Acme_100% Corp  ",
            domain="acme.com",
            industry="Logistics",
            phone="+1-555-0100",
            notes="Priority client",
        ),
    )
    assert c1.name == "Acme_100% Corp"
    assert c1.is_active is True

    c2 = company_service.create_company(
        db_session,
        CompanyCreateRequest(name="Beacon Health", industry="Healthcare"),
    )

    # Case-insensitive duplicate creation -> 409
    with pytest.raises(ConflictError) as dup_exc:
        company_service.create_company(
            db_session,
            CompanyCreateRequest(name="acme_100% corp"),
        )
    assert dup_exc.value.status_code == 409

    # Missing company -> 404
    with pytest.raises(NotFoundError):
        company_service.get_company(db_session, 999_999_999)

    # Wildcard characters % and _ in search must match literally, not match Beacon Health
    literal_res = company_service.list_companies(db_session, search="100%")
    assert literal_res.total == 1
    assert [item.id for item in literal_res.items] == [c1.id]

    underscore_res = company_service.list_companies(db_session, search="Acme_100")
    assert underscore_res.total == 1
    assert underscore_res.items[0].id == c1.id

    # Update company: rename conflict -> 409; clear optional fields cleanly; deactivate
    with pytest.raises(ConflictError):
        company_service.update_company(
            db_session,
            c2.id,
            CompanyUpdateRequest(name="ACME_100% CORP"),
        )

    updated = company_service.update_company(
        db_session,
        c1.id,
        CompanyUpdateRequest(domain=None, notes="   ", is_active=False),
    )
    assert updated.domain is None
    assert updated.notes is None
    assert updated.is_active is False

    # Customer belonging to deactivated company is blocked on login (403 INACTIVE_COMPANY)
    user_repository.create(
        db_session,
        company_id=c1.id,
        full_name="Deactivated Co Customer",
        email="cust@acme.com",
        password_hash=hash_password("CustPass!123"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    db_session.commit()
    with pytest.raises(ForbiddenError) as login_exc:
        auth_service.authenticate_user(
            db_session,
            LoginRequest(email="cust@acme.com", password="CustPass!123"),
        )
    assert login_exc.value.status_code == 403
    assert login_exc.value.code == "INACTIVE_COMPANY"

    # Unrecognized IntegrityError rolls back and re-raises (not swallowed as 409)
    class _FakeDiag:
        constraint_name = "chk_unrelated_company_err"

    class _FakeOrig(Exception):
        diag = _FakeDiag()

    monkeypatch.setattr(
        "app.services.company_service.company_repository.create",
        lambda *_a, **_kw: (_ for _ in ()).throw(IntegrityError("INSERT", {}, _FakeOrig())),
    )
    with pytest.raises(IntegrityError):
        company_service.create_company(
            db_session,
            CompanyCreateRequest(name="Rollback Test Co"),
        )


def test_user_service_staff_creation_role_updates_and_availability(
    db_session: Session,
) -> None:
    """Verify internal staff CRUD, password hashing, availability guards, and Customer blocks."""
    admin = _seed_admin(db_session)

    # Non-admin caller rejected inside service layer (defense-in-depth)
    non_admin = User(
        id=999,
        company_id=None,
        full_name="Not Admin",
        email="notadmin@x.com",
        password_hash="h",
        role=UserRole.TEAM_LEAD.value,
        is_active=True,
    )
    with pytest.raises(ForbiddenError):
        user_service.create_staff_user(
            db_session,
            UserCreateRequest(
                full_name="Staff One",
                email="staff1@nectar.com",
                password="StaffPassword!1",
                role=UserRole.SUPPORT_AGENT,
            ),
            acting_admin=non_admin,
        )

    # Admin creates Support Agent (default availability=False), explicit opted-in Agent (True), and Team Lead
    agent = user_service.create_staff_user(
        db_session,
        UserCreateRequest(
            full_name="Support Agent One",
            email="Agent1@Nectar.com",
            password="StaffPassword!1",
            role=UserRole.SUPPORT_AGENT,
        ),
        acting_admin=admin,
    )
    assert agent.company_id is None
    assert agent.role == UserRole.SUPPORT_AGENT
    assert agent.is_available_for_assignment is False
    assert "password_hash" not in agent.model_dump()

    db_agent = user_repository.get_by_id(db_session, agent.id)
    assert db_agent is not None
    assert db_agent.password_hash.startswith("$argon2id$")
    assert verify_password("StaffPassword!1", db_agent.password_hash) is True

    opted_in_agent = user_service.create_staff_user(
        db_session,
        UserCreateRequest(
            full_name="Support Agent OptedIn",
            email="agent-opted@nectar.com",
            password="StaffPassword!1b",
            role=UserRole.SUPPORT_AGENT,
            is_available_for_assignment=True,
        ),
        acting_admin=admin,
    )
    assert opted_in_agent.role == UserRole.SUPPORT_AGENT
    assert opted_in_agent.is_available_for_assignment is True

    lead = user_service.create_staff_user(
        db_session,
        UserCreateRequest(
            full_name="Lead One",
            email="lead1@nectar.com",
            password="StaffPassword!2",
            role=UserRole.TEAM_LEAD,
        ),
        acting_admin=admin,
    )
    assert lead.is_available_for_assignment is False

    # Explicit True availability is rejected for non-Support Agent roles (schema + service)
    for non_agent_role in (UserRole.TEAM_LEAD, UserRole.ADMIN):
        with pytest.raises(ValidationError):
            UserCreateRequest(
                full_name="Invalid OptIn",
                email="invalid-optin@nectar.com",
                password="StaffPassword!2b",
                role=non_agent_role,
                is_available_for_assignment=True,
            )
        bypass_payload = UserCreateRequest.model_construct(
            full_name="Invalid OptIn",
            email=f"invalid-{non_agent_role.name.lower()}@nectar.com",
            password="StaffPassword!2b",
            role=non_agent_role,
            is_active=True,
            is_available_for_assignment=True,
        )
        with pytest.raises(BusinessRuleError) as create_avail_exc:
            user_service.create_staff_user(
                db_session,
                bypass_payload,
                acting_admin=admin,
            )
        assert create_avail_exc.value.code == "INVALID_AVAILABILITY"

    # Duplicate email -> 409
    with pytest.raises(ConflictError):
        user_service.create_staff_user(
            db_session,
            UserCreateRequest(
                full_name="Dup Agent",
                email="agent1@nectar.com",
                password="StaffPassword!3",
                role=UserRole.SUPPORT_AGENT,
            ),
            acting_admin=admin,
        )

    # Toggle Support Agent availability on -> off separately by Admin
    enabled = user_service.update_agent_availability(
        db_session,
        target_user_id=agent.id,
        payload=AgentAvailabilityUpdateRequest(is_available_for_assignment=True),
        acting_admin=admin,
    )
    assert enabled.is_available_for_assignment is True

    toggled = user_service.update_agent_availability(
        db_session,
        target_user_id=agent.id,
        payload=AgentAvailabilityUpdateRequest(is_available_for_assignment=False),
        acting_admin=admin,
    )
    assert toggled.is_available_for_assignment is False

    # Non-Support Agent availability update rejected (422) via both endpoints/paths
    with pytest.raises(BusinessRuleError) as avail_exc:
        user_service.update_agent_availability(
            db_session,
            target_user_id=lead.id,
            payload=AgentAvailabilityUpdateRequest(is_available_for_assignment=True),
            acting_admin=admin,
        )
    assert avail_exc.value.code == "INVALID_AVAILABILITY"

    with pytest.raises(BusinessRuleError) as update_avail_exc:
        user_service.update_user(
            db_session,
            target_user_id=lead.id,
            payload=UserUpdateRequest(is_available_for_assignment=True),
            acting_admin=admin,
        )
    assert update_avail_exc.value.code == "INVALID_AVAILABILITY"

    # Promoting an available Support Agent -> Team Lead automatically resets availability to False
    promoted = user_service.update_user(
        db_session,
        target_user_id=opted_in_agent.id,
        payload=UserUpdateRequest(role=UserRole.TEAM_LEAD),
        acting_admin=admin,
    )
    assert promoted.role == UserRole.TEAM_LEAD
    assert promoted.is_available_for_assignment is False

    # Promoting Support Agent One -> Team Lead also works and keeps availability False
    promoted_one = user_service.update_user(
        db_session,
        target_user_id=agent.id,
        payload=UserUpdateRequest(role=UserRole.TEAM_LEAD),
        acting_admin=admin,
    )
    assert promoted_one.role == UserRole.TEAM_LEAD
    assert promoted_one.is_available_for_assignment is False

    # Staff -> Customer and Customer -> Staff transitions are both forbidden (422)
    with pytest.raises(BusinessRuleError) as conv1:
        user_service.update_user(
            db_session,
            target_user_id=agent.id,
            payload=UserUpdateRequest(role=UserRole.CUSTOMER),
            acting_admin=admin,
        )
    assert conv1.value.code == "INVALID_ROLE_TRANSITION"

    co = Company(name="User Test Co", is_active=True)
    db_session.add(co)
    db_session.flush()
    cust = user_repository.create(
        db_session,
        company_id=co.id,
        full_name="Client User",
        email="client@usertest.com",
        password_hash=hash_password("ClientPass!1"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    db_session.commit()

    with pytest.raises(BusinessRuleError) as conv2:
        user_service.update_user(
            db_session,
            target_user_id=cust.id,
            payload=UserUpdateRequest(role=UserRole.SUPPORT_AGENT),
            acting_admin=admin,
        )
    assert conv2.value.code == "INVALID_ROLE_TRANSITION"

    # Directory filtering & search
    listed = user_service.list_users(
        db_session,
        acting_admin=admin,
        role=UserRole.TEAM_LEAD,
        search="Support",
    )
    assert listed.total == 2
    assert [item.id for item in listed.items] == [agent.id, opted_in_agent.id]


def test_admin_self_protection_and_last_admin_guard(db_session: Session) -> None:
    """Verify Admins cannot self-demote/self-deactivate or remove the last active Admin."""
    admin1 = _seed_admin(db_session, email="solo-admin@nectar.com")
    admin2 = user_service.create_staff_user(
        db_session,
        UserCreateRequest(
            full_name="Admin Two",
            email="admin2@nectar.com",
            password="AdminPass!456",
            role=UserRole.ADMIN,
        ),
        acting_admin=admin1,
    )

    # Admin cannot self-deactivate or self-demote
    with pytest.raises(BusinessRuleError) as self_deact:
        user_service.update_user(
            db_session,
            target_user_id=admin1.id,
            payload=UserUpdateRequest(is_active=False),
            acting_admin=admin1,
        )
    assert self_deact.value.code == "SELF_DEACTIVATION_FORBIDDEN"

    with pytest.raises(BusinessRuleError) as self_demote:
        user_service.update_user(
            db_session,
            target_user_id=admin1.id,
            payload=UserUpdateRequest(role=UserRole.TEAM_LEAD),
            acting_admin=admin1,
        )
    assert self_demote.value.code == "SELF_DEMOTION_FORBIDDEN"

    # Admin1 CAN deactivate Admin2 while Admin1 remains active
    deactivated_2 = user_service.update_user(
        db_session,
        target_user_id=admin2.id,
        payload=UserUpdateRequest(is_active=False),
        acting_admin=admin1,
    )
    assert deactivated_2.is_active is False

    # Now Admin1 is the last active Admin; even another actor cannot deactivate Admin1
    other_actor = User(
        id=999_999,
        company_id=None,
        full_name="Simulated Other Admin",
        email="other@nectar.com",
        password_hash="h",
        role=UserRole.ADMIN.value,
        is_active=True,
    )
    with pytest.raises(BusinessRuleError) as last_exc:
        user_service.update_user(
            db_session,
            target_user_id=admin1.id,
            payload=UserUpdateRequest(is_active=False),
            acting_admin=other_actor,
        )
    assert last_exc.value.code == "LAST_ADMIN_PROTECTED"


def test_concurrent_last_admin_protection_prevents_mutual_deactivation(
    test_engine: Engine,
) -> None:
    """Verify concurrent Admin mutations lock in ID order and keep at least one active Admin."""
    emails = ["conc-admin1@nectar.com", "conc-admin2@nectar.com"]
    created_ids: list[int] = []

    setup_db = _open_verified_session(test_engine)
    try:
        a1 = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Concurrent Admin 1",
            email=emails[0],
            password_hash=hash_password("AdminPass!1"),
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        )
        a2 = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Concurrent Admin 2",
            email=emails[1],
            password_hash=hash_password("AdminPass!2"),
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        )
        setup_db.commit()
        created_ids.extend([a1.id, a2.id])
    finally:
        setup_db.close()

    session1 = _open_verified_session(test_engine)
    session2 = _open_verified_session(test_engine)
    barrier = threading.Barrier(2, timeout=10.0)
    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _deactivate_other(
        sess: Session,
        target_id: int,
        actor: User,
        out: _WorkerOutcome,
    ) -> None:
        try:
            barrier.wait()
            out.value = user_service.update_user(
                sess,
                target_user_id=target_id,
                payload=UserUpdateRequest(is_active=False),
                acting_admin=actor,
            )
        except BaseException as exc:  # noqa: BLE001
            barrier.abort()
            out.error = exc

    t1 = threading.Thread(
        target=_deactivate_other,
        args=(session1, created_ids[1], a1, out1),
        name="admin-race-1",
    )
    t2 = threading.Thread(
        target=_deactivate_other,
        args=(session2, created_ids[0], a2, out2),
        name="admin-race-2",
    )

    try:
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        assert not t1.is_alive() and not t2.is_alive()

        outcomes = [out1, out2]
        successes = [o for o in outcomes if o.error is None]
        blocked = [
            o
            for o in outcomes
            if isinstance(o.error, BusinessRuleError)
            and o.error.code == "LAST_ADMIN_PROTECTED"
        ]
        others = [o for o in outcomes if o not in successes and o not in blocked]

        assert not others, f"Unexpected worker error(s): {[o.error for o in others]!r}"
        assert len(successes) == 1
        assert len(blocked) == 1

        verify_db = _open_verified_session(test_engine)
        try:
            active_admins = verify_db.scalar(
                select(func.count(User.id)).where(
                    User.id.in_(created_ids),
                    User.role == UserRole.ADMIN.value,
                    User.is_active.is_(True),
                )
            )
            assert active_admins == 1
        finally:
            verify_db.close()
    finally:
        barrier.abort()
        if t1.is_alive():
            t1.join(timeout=5.0)
        if t2.is_alive():
            t2.join(timeout=5.0)
        if not t1.is_alive():
            with suppress(Exception):
                session1.close()
        if not t2.is_alive():
            with suppress(Exception):
                session2.close()

        cleanup_db = _open_verified_session(test_engine)
        try:
            cleanup_db.execute(delete(User).where(User.id.in_(created_ids)))
            cleanup_db.commit()
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(User.id.in_(created_ids))
                )
                == 0
            )
        finally:
            cleanup_db.close()


def test_invitation_service_generation_hashing_listing_usage_and_revocation(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify CSPRNG code generation, HMAC storage, one-time disclosure, revocation, and registration integration."""
    _patch_mgmt_settings(monkeypatch)
    admin = _seed_admin(db_session, email="inv-admin@nectar.com")

    active_co = company_service.create_company(
        db_session,
        CompanyCreateRequest(name="Invite Active Co"),
    )
    inactive_co = company_service.create_company(
        db_session,
        CompanyCreateRequest(name="Invite Inactive Co", is_active=False),
    )

    # Inactive or nonexistent company rejected
    with pytest.raises(NotFoundError):
        invitation_service.create_invitation(
            db_session,
            payload=InvitationCreateRequest(company_id=999_999_999),
            acting_admin=admin,
        )
    with pytest.raises(BusinessRuleError) as inact_exc:
        invitation_service.create_invitation(
            db_session,
            payload=InvitationCreateRequest(company_id=inactive_co.id),
            acting_admin=admin,
        )
    assert inact_exc.value.code == "INACTIVE_COMPANY"

    future_expiry = datetime.now(UTC) + timedelta(days=7)
    created = invitation_service.create_invitation(
        db_session,
        payload=InvitationCreateRequest(
            company_id=active_co.id,
            label="Partner Onboarding",
            max_uses=2,
            expires_at=future_expiry,
        ),
        acting_admin=admin,
    )
    assert created.invitation_code.startswith("ND-")
    assert created.created_by_user_id == admin.id
    assert created.max_uses == 2
    assert created.used_count == 0
    assert created.is_expired is False
    assert created.is_exhausted is False

    # Persisted row must store ONLY HMAC-SHA256 hash, never plaintext
    db_inv = db_session.get(CompanyInvitation, created.id)
    assert db_inv is not None
    assert db_inv.code_hash == hash_invitation_code(created.invitation_code)
    assert db_inv.code_hash != created.invitation_code

    # Listing omits both code_hash and invitation_code
    listed = invitation_service.list_invitations(
        db_session,
        acting_admin=admin,
        company_id=active_co.id,
    )
    assert listed.total == 1
    dumped_item = listed.items[0].model_dump()
    assert "code_hash" not in dumped_item
    assert "invitation_code" not in dumped_item

    # Generated code works immediately with Module 2 Customer registration
    reg_res = auth_service.register_customer(
        db_session,
        RegisterCustomerRequest(
            full_name="Invited Customer",
            email="invited@activeco.com",
            password="InvitedPassword!1",
            invitation_code=created.invitation_code.lower(),
        ),
    )
    assert reg_res.user.company_id == active_co.id
    assert reg_res.user.role == UserRole.CUSTOMER

    # Revoking invitation blocks subsequent registration with generic 400
    revoked = invitation_service.revoke_invitation(
        db_session,
        invitation_id=created.id,
        acting_admin=admin,
    )
    assert revoked.is_active is False
    assert revoked.used_count == 1
    assert "invitation_code" not in revoked.model_dump()

    with pytest.raises(BadRequestError) as rev_err:
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Late Customer",
                email="late@activeco.com",
                password="InvitedPassword!2",
                invitation_code=created.invitation_code,
            ),
        )
    assert rev_err.value.status_code == 400
    assert rev_err.value.code == "INVALID_INVITATION"


def test_concurrent_last_admin_demotion_prevents_mutual_demotion(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify PostgreSQL locks serialize concurrent Admin demotions to Team Lead."""
    emails = ["conc-demote1@nectar.com", "conc-demote2@nectar.com"]
    created_ids: list[int] = []

    setup_db = _open_verified_session(test_engine)
    try:
        a1 = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Concurrent Demote Admin 1",
            email=emails[0],
            password_hash=hash_password("AdminPass!1"),
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        )
        a2 = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Concurrent Demote Admin 2",
            email=emails[1],
            password_hash=hash_password("AdminPass!2"),
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        )
        setup_db.commit()
        created_ids.extend([a1.id, a2.id])
        setup_db.expunge_all()

        total_active_admins = setup_db.scalar(
            select(func.count(User.id)).where(
                User.role == UserRole.ADMIN.value,
                User.is_active.is_(True),
            )
        )
        assert total_active_admins == 2
        setup_db.rollback()
    finally:
        setup_db.close()

    session1 = _open_verified_session(test_engine)
    session2 = _open_verified_session(test_engine)
    pid2_holder: dict[str, int] = {}

    t1_holding_lock = threading.Event()
    release_t1 = threading.Event()
    t2_about_to_lock = threading.Event()

    real_get_active_admins = user_repository.get_active_admin_ids_for_update

    def _synchronized_get_active_admins(db: Session) -> list[int]:
        if db is session1:
            admin_ids = real_get_active_admins(db)
            t1_holding_lock.set()
            if not release_t1.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_t1 event.")
            return admin_ids
        if db is session2:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            pid2_holder["pid"] = int(
                db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            )
            t2_about_to_lock.set()
            return real_get_active_admins(db)
        return real_get_active_admins(db)

    monkeypatch.setattr(
        "app.services.user_service.user_repository.get_active_admin_ids_for_update",
        _synchronized_get_active_admins,
    )

    out1 = _WorkerOutcome()
    out2 = _WorkerOutcome()

    def _demote(
        sess: Session,
        target_id: int,
        actor: User,
        out: _WorkerOutcome,
    ) -> None:
        try:
            out.value = user_service.update_user(
                sess,
                target_user_id=target_id,
                payload=UserUpdateRequest(role=UserRole.TEAM_LEAD),
                acting_admin=actor,
            )
        except BaseException as exc:  # noqa: BLE001
            out.error = exc

    t1 = threading.Thread(
        target=_demote,
        args=(session1, created_ids[1], a1, out1),
        name="admin-demote-1",
    )
    t2 = threading.Thread(
        target=_demote,
        args=(session2, created_ids[0], a2, out2),
        name="admin-demote-2",
    )

    try:
        t1.start()
        assert t1_holding_lock.wait(timeout=5.0), (
            f"Thread 1 never acquired admin locks (out1.error={out1.error!r})."
        )

        t2.start()
        assert t2_about_to_lock.wait(timeout=5.0), "Thread 2 did not reach admin locks."
        _wait_for_pg_lock(test_engine, pid2_holder["pid"], timeout_seconds=10.0)
        assert out2.value is None and out2.error is None

        release_t1.set()

        t1.join(timeout=10.0)
        t2.join(timeout=10.0)
        assert not t1.is_alive(), "Thread 1 failed to exit cleanly."
        assert not t2.is_alive(), "Thread 2 failed to exit cleanly."

        assert out1.error is None, f"Unexpected Thread 1 error: {out1.error!r}"
        assert out1.value is not None
        assert out1.value.role == UserRole.TEAM_LEAD

        assert isinstance(out2.error, BusinessRuleError), (
            f"Expected Thread 2 BusinessRuleError, got value={out2.value!r} err={out2.error!r}"
        )
        assert out2.error.status_code == 422
        assert out2.error.code == "LAST_ADMIN_PROTECTED"

        verify_db = _open_verified_session(test_engine)
        try:
            active_admins = verify_db.scalar(
                select(func.count(User.id)).where(
                    User.id.in_(created_ids),
                    User.role == UserRole.ADMIN.value,
                    User.is_active.is_(True),
                )
            )
            assert active_admins == 1
            verify_db.rollback()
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

        cleanup_db = _open_verified_session(test_engine)
        try:
            cleanup_db.execute(delete(User).where(User.id.in_(created_ids)))
            cleanup_db.commit()
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(User.id.in_(created_ids))
                )
                == 0
            )
        finally:
            cleanup_db.close()


def test_concurrent_invitation_revocation_vs_customer_registration(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify PostgreSQL FOR UPDATE serializes revocation before registration."""
    _patch_mgmt_settings(monkeypatch)
    company_ids: list[int] = []
    admin_ids: list[int] = []
    customer_email = "revoked-race-customer@concurrent.com"

    setup_db = _open_verified_session(test_engine)
    try:
        admin = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Revoke Race Admin",
            email="revoke-race-admin@nectar.com",
            password_hash=hash_password("AdminPass!789"),
            role=UserRole.ADMIN,
            is_active=True,
            is_available_for_assignment=False,
        )
        setup_db.commit()
        admin_ids.append(admin.id)

        co = company_service.create_company(
            setup_db,
            CompanyCreateRequest(name="Concurrent Revoke Race Co"),
        )
        company_ids.append(co.id)

        created_inv = invitation_service.create_invitation(
            setup_db,
            payload=InvitationCreateRequest(
                company_id=co.id,
                label="Concurrent Revocation Race",
                max_uses=1,
            ),
            acting_admin=admin,
        )
    finally:
        setup_db.close()

    session_revoke = _open_verified_session(test_engine)
    session_register = _open_verified_session(test_engine)
    reg_pid_holder: dict[str, int] = {}

    revoke_holding_lock = threading.Event()
    release_revoke = threading.Event()
    register_about_to_lock = threading.Event()

    real_get_by_id_for_update = invitation_repository.get_by_id_for_update
    real_get_by_code_hash_for_update = invitation_repository.get_by_code_hash_for_update

    def _synchronized_get_by_id_for_update(
        db: Session,
        invitation_id: int,
    ) -> CompanyInvitation | None:
        if db is session_revoke:
            locked = real_get_by_id_for_update(db, invitation_id)
            revoke_holding_lock.set()
            if not release_revoke.wait(timeout=10.0):
                raise RuntimeError("Timed out waiting for release_revoke event.")
            return locked
        return real_get_by_id_for_update(db, invitation_id)

    def _synchronized_get_by_code_hash_for_update(
        db: Session,
        code_hash: str,
    ) -> CompanyInvitation | None:
        if db is session_register:
            db.execute(text("SET LOCAL lock_timeout = '15000ms'"))
            reg_pid_holder["pid"] = int(
                db.execute(text("SELECT pg_backend_pid()")).scalar_one()
            )
            register_about_to_lock.set()
            return real_get_by_code_hash_for_update(db, code_hash)
        return real_get_by_code_hash_for_update(db, code_hash)

    monkeypatch.setattr(
        "app.services.invitation_service.invitation_repository.get_by_id_for_update",
        _synchronized_get_by_id_for_update,
    )
    monkeypatch.setattr(
        "app.services.auth_service.invitation_repository.get_by_code_hash_for_update",
        _synchronized_get_by_code_hash_for_update,
    )

    revoke_out = _WorkerOutcome()
    reg_out = _WorkerOutcome()

    def _revoke_worker() -> None:
        try:
            revoke_out.value = invitation_service.revoke_invitation(
                session_revoke,
                invitation_id=created_inv.id,
                acting_admin=admin,
            )
        except BaseException as exc:  # noqa: BLE001
            revoke_out.error = exc

    def _register_worker() -> None:
        try:
            reg_out.value = auth_service.register_customer(
                session_register,
                RegisterCustomerRequest(
                    full_name="Race Customer",
                    email=customer_email,
                    password="ValidRacePassword!1",
                    invitation_code=created_inv.invitation_code,
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            reg_out.error = exc

    t_revoke = threading.Thread(target=_revoke_worker, name="revoke-worker")
    t_register = threading.Thread(target=_register_worker, name="register-worker")

    try:
        t_revoke.start()
        assert revoke_holding_lock.wait(timeout=5.0), (
            "Revoke thread never acquired invitation FOR UPDATE lock."
        )

        t_register.start()
        assert register_about_to_lock.wait(timeout=5.0), (
            "Register thread did not reach invitation FOR UPDATE lock."
        )
        _wait_for_pg_lock(test_engine, reg_pid_holder["pid"], timeout_seconds=10.0)
        assert reg_out.value is None and reg_out.error is None

        release_revoke.set()

        t_revoke.join(timeout=10.0)
        t_register.join(timeout=10.0)
        assert not t_revoke.is_alive(), "Revoke thread failed to exit cleanly."
        assert not t_register.is_alive(), "Register thread failed to exit cleanly."

        assert revoke_out.error is None, f"Unexpected revoke error: {revoke_out.error!r}"
        assert revoke_out.value is not None
        assert revoke_out.value.is_active is False
        assert revoke_out.value.used_count == 0

        assert isinstance(reg_out.error, BadRequestError), (
            f"Expected BadRequestError, got value={reg_out.value!r} err={reg_out.error!r}"
        )
        assert reg_out.error.status_code == 400
        assert reg_out.error.code == "INVALID_INVITATION"

        verify_db = _open_verified_session(test_engine)
        try:
            refreshed_inv = verify_db.get(CompanyInvitation, created_inv.id)
            assert refreshed_inv is not None
            assert refreshed_inv.is_active is False
            assert refreshed_inv.used_count == 0
            assert (
                verify_db.scalar(
                    select(func.count(User.id)).where(User.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                verify_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                verify_db.scalar(
                    select(func.count(User.id)).where(
                        func.lower(User.email) == customer_email
                    )
                )
                == 0
            )
            verify_db.rollback()
        finally:
            verify_db.close()
    finally:
        release_revoke.set()
        if t_revoke.is_alive():
            t_revoke.join(timeout=12.0)
        if t_register.is_alive():
            t_register.join(timeout=18.0)

        if not t_revoke.is_alive():
            with suppress(Exception):
                session_revoke.close()
        if not t_register.is_alive():
            with suppress(Exception):
                session_register.close()

        cleanup_db = _open_verified_session(test_engine)
        try:
            if company_ids:
                cleanup_db.execute(
                    delete(Contact).where(Contact.company_id.in_(company_ids))
                )
                cleanup_db.execute(
                    delete(User).where(User.company_id.in_(company_ids))
                )
                cleanup_db.execute(
                    delete(CompanyInvitation).where(
                        CompanyInvitation.company_id.in_(company_ids)
                    )
                )
                cleanup_db.execute(
                    delete(Company).where(Company.id.in_(company_ids))
                )
            cleanup_db.execute(
                delete(Contact).where(func.lower(Contact.email) == customer_email)
            )
            cleanup_db.execute(
                delete(User).where(func.lower(User.email) == customer_email)
            )
            if admin_ids:
                cleanup_db.execute(delete(User).where(User.id.in_(admin_ids)))
            cleanup_db.commit()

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
            assert (
                cleanup_db.scalar(
                    select(func.count(Contact.id)).where(Contact.company_id.in_(company_ids))
                )
                == 0
            )
            assert (
                cleanup_db.scalar(
                    select(func.count(User.id)).where(
                        (User.company_id.in_(company_ids))
                        | (User.id.in_(admin_ids))
                        | (func.lower(User.email) == customer_email)
                    )
                )
                == 0
            )
        finally:
            cleanup_db.close()
