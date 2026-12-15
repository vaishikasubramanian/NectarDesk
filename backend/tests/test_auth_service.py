"""Unit and service-level integration tests for Stage 2.2 repositories, schemas, and auth_service."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError
from pydantic import ValidationError
import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
)
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_invitation_code,
    hash_password,
    verify_password,
)
from app.models import Company, CompanyInvitation, Contact, User, UserRole
from app.repositories import (
    company_repository,
    contact_repository,
    invitation_repository,
    user_repository,
)
from app.schemas.auth import (
    AuthTokenResponse,
    LoginRequest,
    RegisterCustomerRequest,
    UserResponse,
)
from app.services import auth_service

TEST_SECRET_KEY = "service-test-jwt-secret-key-at-least-48-chars-001"
TEST_INVITATION_PEPPER = "service-test-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _patch_test_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    secret_key: str | None = TEST_SECRET_KEY,
    invitation_pepper: str | None = TEST_INVITATION_PEPPER,
    access_token_expire_minutes: int = 60,
) -> Settings:
    """Isolate config/security/service settings from root .env during tests."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=secret_key,
        INVITATION_PEPPER=invitation_pepper,
        ACCESS_TOKEN_EXPIRE_MINUTES=access_token_expire_minutes,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    return cfg


def _seed_company_and_invitation(
    db: Session,
    *,
    company_name: str = "Acme Logistics",
    company_active: bool = True,
    plain_code: str = "ACME-DEMO-2026",
    max_uses: int | None = None,
    used_count: int = 0,
    expires_at: datetime | None = None,
    invitation_active: bool = True,
) -> tuple[Company, CompanyInvitation]:
    """Create and savepoint-commit Company and hashed CompanyInvitation for service tests."""
    company = Company(name=company_name, is_active=company_active)
    db.add(company)
    db.flush()

    invitation = CompanyInvitation(
        company_id=company.id,
        code_hash=hash_invitation_code(plain_code),
        label="Test Onboarding",
        max_uses=max_uses,
        used_count=used_count,
        expires_at=expires_at,
        is_active=invitation_active,
    )
    db.add(invitation)
    db.commit()
    return company, invitation


def test_auth_schemas_validation() -> None:
    """Verify Pydantic validation rules, trimming/lowercasing, and extra field rejection."""
    reg = RegisterCustomerRequest(
        full_name="  Alice Example  ",
        email="  Alice.User@Acme.COM  ",
        password="my pass word 123",
        invitation_code="  acme-2026 ",
    )
    assert reg.full_name == "Alice Example"
    assert reg.email == "alice.user@acme.com"
    assert reg.password == "my pass word 123"
    assert reg.invitation_code == "acme-2026"

    # Reject client-supplied role, company_id, or whitespace-only passwords
    with pytest.raises(ValidationError):
        RegisterCustomerRequest(
            full_name="Alice",
            email="alice@acme.com",
            password="ValidPassword123",
            invitation_code="ACME-2026",
            role="Admin",  # type: ignore[call-arg]
        )

    with pytest.raises(ValidationError):
        RegisterCustomerRequest(
            full_name="Alice",
            email="alice@acme.com",
            password="        ",
            invitation_code="ACME-2026",
        )

    with pytest.raises(ValidationError):
        RegisterCustomerRequest(
            full_name=" A ",
            email="alice@acme.com",
            password="ValidPassword123",
            invitation_code="   ",
        )

    login = LoginRequest(email="  Admin@Nectar.IO ", password=" my secret ")
    assert login.email == "admin@nectar.io"
    assert login.password == " my secret "

    with pytest.raises(ValidationError):
        LoginRequest(email="admin@nectar.io", password="")

    # UserResponse excludes password_hash
    now = datetime.now(UTC)
    orm_user = User(
        id=1,
        company_id=2,
        full_name="Alice",
        email="alice@acme.com",
        password_hash="should-never-appear",
        role=UserRole.CUSTOMER.value,
        is_active=True,
        is_available_for_assignment=False,
        created_at=now,
    )
    user_dto = UserResponse.model_validate(orm_user)
    dumped = user_dto.model_dump()
    assert "password_hash" not in dumped
    assert dumped["role"] == UserRole.CUSTOMER


def test_auth_repositories(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify case-insensitive lookups, company scoping, and invitation row locking."""
    _patch_test_settings(monkeypatch)
    company, invitation = _seed_company_and_invitation(
        db_session,
        company_name="Beacon Health",
        plain_code="BEACON-2026",
    )
    other_company = Company(name="Other Org")
    db_session.add(other_company)
    db_session.flush()

    user = user_repository.create(
        db_session,
        company_id=company.id,
        full_name="Bob Patient",
        email="bob@beacon.com",
        password_hash=hash_password("SecretPass123!"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db_session,
        company_id=company.id,
        user_id=user.id,
        full_name="Bob Patient",
        email="bob@beacon.com",
    )
    contact_repository.create(
        db_session,
        company_id=other_company.id,
        full_name="Shared Email",
        email="bob@beacon.com",
    )
    db_session.commit()

    found_company = company_repository.get_by_name_ci(db_session, "  beacon health ")
    assert found_company is not None and found_company.id == company.id

    found_user = user_repository.get_by_email_ci(db_session, "  BOB@BEACON.COM ")
    assert found_user is not None and found_user.id == user.id
    assert found_user.company is not None and found_user.company.id == company.id

    found_by_id = user_repository.get_by_id_with_company(db_session, user.id)
    assert found_by_id is not None and found_by_id.company is not None

    scoped_contact = contact_repository.get_by_company_and_email_ci(
        db_session,
        company.id,
        "BOB@BEACON.COM",
    )
    assert scoped_contact is not None and scoped_contact.id == contact.id
    assert contact_repository.get_by_user_id(db_session, user.id) is not None

    locked_inv = invitation_repository.get_by_code_hash_for_update(
        db_session,
        invitation.code_hash,
    )
    assert locked_inv is not None
    assert locked_inv.id == invitation.id
    assert locked_inv.company.id == company.id


def test_register_customer_success_and_crm_contact_linking(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Customer registration creates user/contact and preserves CRM details on link."""
    _patch_test_settings(monkeypatch)
    company, invitation = _seed_company_and_invitation(
        db_session,
        company_name="Acme Logistics",
        plain_code="ACME-JOIN-2026",
    )

    # Pre-existing unlinked active CRM contact should preserve its CRM details
    crm_contact = Contact(
        company_id=company.id,
        user_id=None,
        full_name="Existing CRM Name",
        email="crm.user@acme.com",
        phone="+1-555-0199",
        job_title="Operations Lead",
        is_active=True,
    )
    db_session.add(crm_contact)
    db_session.commit()

    # 1. Brand new customer registration with mixed-case/padded invitation code
    res_new = auth_service.register_customer(
        db_session,
        RegisterCustomerRequest(
            full_name="Alice New",
            email="Alice.New@Acme.com",
            password="StrongPassword!1",
            invitation_code="  acme-join-2026 ",
        ),
    )
    assert isinstance(res_new, AuthTokenResponse)
    assert res_new.token_type == "bearer"
    assert res_new.expires_in == 3600
    assert res_new.user.role == UserRole.CUSTOMER
    assert res_new.user.company_id == company.id
    assert res_new.user.is_available_for_assignment is False

    token_claims = decode_access_token(res_new.access_token)
    assert token_claims.user_id == res_new.user.id
    assert token_claims.role == UserRole.CUSTOMER
    assert token_claims.company_id == company.id

    db_user = user_repository.get_by_id(db_session, res_new.user.id)
    assert db_user is not None
    assert db_user.password_hash.startswith("$argon2id$")
    assert verify_password("StrongPassword!1", db_user.password_hash) is True

    created_contact = contact_repository.get_by_user_id(db_session, db_user.id)
    assert created_contact is not None
    assert created_contact.company_id == company.id
    assert created_contact.email == "alice.new@acme.com"

    # 2. Registration matching an active unlinked CRM contact preserves CRM attributes
    res_linked = auth_service.register_customer(
        db_session,
        RegisterCustomerRequest(
            full_name="Different Form Name",
            email="CRM.USER@acme.com",
            password="StrongPassword!2",
            invitation_code="ACME-JOIN-2026",
        ),
    )
    db_session.expire_all()
    refreshed_crm = db_session.get(Contact, crm_contact.id)
    assert refreshed_crm is not None
    assert refreshed_crm.user_id == res_linked.user.id
    assert refreshed_crm.full_name == "Existing CRM Name"
    assert refreshed_crm.phone == "+1-555-0199"
    assert refreshed_crm.job_title == "Operations Lead"

    refreshed_inv = db_session.get(CompanyInvitation, invitation.id)
    assert refreshed_inv is not None
    assert refreshed_inv.used_count == 2
    assert refreshed_inv.code_hash == hash_invitation_code("ACME-JOIN-2026")
    assert refreshed_inv.code_hash != "ACME-JOIN-2026"
    assert refreshed_inv.code_hash != "acme-join-2026"


def test_register_customer_rejections_and_inactive_contact(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify generic 400 on invalid invitations, 403 on inactive contact, and 409 on duplicate email."""
    _patch_test_settings(monkeypatch)
    company, valid_inv = _seed_company_and_invitation(
        db_session,
        company_name="Secure Co",
        plain_code="SECURE-VALID",
    )
    _, expired_inv = _seed_company_and_invitation(
        db_session,
        company_name="Expired Holder",
        plain_code="SECURE-EXPIRED",
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    _, revoked_inv = _seed_company_and_invitation(
        db_session,
        company_name="Revoked Holder",
        plain_code="SECURE-REVOKED",
        invitation_active=False,
    )
    _, inactive_comp_inv = _seed_company_and_invitation(
        db_session,
        company_name="Disabled Client",
        company_active=False,
        plain_code="DISABLED-COMP",
    )

    existing_user = user_repository.create(
        db_session,
        company_id=company.id,
        full_name="Existing Customer",
        email="taken@secure.com",
        password_hash=hash_password("ValidPass!123"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    inactive_contact = Contact(
        company_id=company.id,
        user_id=None,
        full_name="Dormant Contact",
        email="dormant@secure.com",
        is_active=False,
    )
    db_session.add(inactive_contact)
    db_session.commit()

    # Invalid, expired, revoked, and inactive-company codes must all fail identically with 400
    expected_messages: set[str] = set()
    for bad_code in (
        "DOES-NOT-EXIST",
        "SECURE-EXPIRED",
        "SECURE-REVOKED",
        "DISABLED-COMP",
    ):
        with pytest.raises(BadRequestError) as exc_info:
            auth_service.register_customer(
                db_session,
                RegisterCustomerRequest(
                    full_name="Probe User",
                    email="taken@secure.com",  # Even if email exists, bad code returns generic 400
                    password="ValidPassword!1",
                    invitation_code=bad_code,
                ),
            )
        assert exc_info.value.status_code == 400
        assert exc_info.value.code == "INVALID_INVITATION"
        expected_messages.add(exc_info.value.message)
    assert len(expected_messages) == 1

    # Duplicate email with valid invitation returns 409 without consuming invitation use
    with pytest.raises(ConflictError) as dup_exc:
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Duplicate",
                email="TAKEN@SECURE.COM",
                password="ValidPassword!1",
                invitation_code="SECURE-VALID",
            ),
        )
    assert dup_exc.value.status_code == 409

    # Inactive CRM contact must be rejected with 403 and never reactivated
    with pytest.raises(ForbiddenError) as contact_exc:
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Dormant User",
                email="dormant@secure.com",
                password="ValidPassword!1",
                invitation_code="SECURE-VALID",
            ),
        )
    assert contact_exc.value.status_code == 403
    assert contact_exc.value.code == "INACTIVE_CONTACT"

    db_session.expire_all()
    assert db_session.get(CompanyInvitation, valid_inv.id).used_count == 0  # type: ignore[union-attr]
    assert db_session.get(CompanyInvitation, expired_inv.id).used_count == 0  # type: ignore[union-attr]
    assert db_session.get(CompanyInvitation, revoked_inv.id).used_count == 0  # type: ignore[union-attr]
    assert db_session.get(CompanyInvitation, inactive_comp_inv.id).used_count == 0  # type: ignore[union-attr]
    refreshed_inactive = db_session.get(Contact, inactive_contact.id)
    assert refreshed_inactive is not None
    assert refreshed_inactive.is_active is False
    assert refreshed_inactive.user_id is None
    assert existing_user.id is not None


def test_sequential_invitation_usage_limits(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify max_uses=1 allows one registration and max_uses=2 allows two."""
    _patch_test_settings(monkeypatch)
    _, one_time_inv = _seed_company_and_invitation(
        db_session,
        company_name="OneTime Co",
        plain_code="ONE-TIME-CODE",
        max_uses=1,
    )
    _, two_use_inv = _seed_company_and_invitation(
        db_session,
        company_name="TwoUse Co",
        plain_code="TWO-USE-CODE",
        max_uses=2,
    )

    auth_service.register_customer(
        db_session,
        RegisterCustomerRequest(
            full_name="First OneTime",
            email="one1@onetime.com",
            password="ValidPassword!1",
            invitation_code="ONE-TIME-CODE",
        ),
    )
    assert db_session.get(CompanyInvitation, one_time_inv.id).used_count == 1  # type: ignore[union-attr]

    with pytest.raises(BadRequestError) as exhausted_exc:
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Second OneTime",
                email="one2@onetime.com",
                password="ValidPassword!1",
                invitation_code="ONE-TIME-CODE",
            ),
        )
    assert exhausted_exc.value.status_code == 400
    assert user_repository.get_by_email_ci(db_session, "one2@onetime.com") is None

    for idx in (1, 2):
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name=f"TwoUser {idx}",
                email=f"two{idx}@twouse.com",
                password="ValidPassword!1",
                invitation_code="TWO-USE-CODE",
            ),
        )
    assert db_session.get(CompanyInvitation, two_use_inv.id).used_count == 2  # type: ignore[union-attr]

    with pytest.raises(BadRequestError):
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="TwoUser 3",
                email="two3@twouse.com",
                password="ValidPassword!1",
                invitation_code="TWO-USE-CODE",
            ),
        )


def test_register_rollback_on_token_failure_and_unrecognized_integrity_error(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify pre-commit failure rolls back user/contact/usage and unrecognized IntegrityError re-raises."""
    _patch_test_settings(monkeypatch)
    _, inv = _seed_company_and_invitation(
        db_session,
        company_name="Rollback Co",
        plain_code="ROLLBACK-2026",
        max_uses=1,
    )

    def _failing_token(**_kwargs: object) -> str:
        raise RuntimeError("Simulated token mint failure")

    monkeypatch.setattr("app.services.auth_service.create_access_token", _failing_token)

    with pytest.raises(RuntimeError, match="Simulated token mint failure"):
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Rolled Back User",
                email="rollback@co.com",
                password="ValidPassword!1",
                invitation_code="ROLLBACK-2026",
            ),
        )

    db_session.expire_all()
    assert user_repository.get_by_email_ci(db_session, "rollback@co.com") is None
    assert db_session.scalar(select(func.count(Contact.id))) == 0
    assert db_session.get(CompanyInvitation, inv.id).used_count == 0  # type: ignore[union-attr]

    # Unrecognized DB IntegrityError must NOT be converted into duplicate-email ConflictError
    class _FakeDiag:
        constraint_name = "chk_some_unrelated_constraint"

    class _FakeOrig(Exception):
        diag = _FakeDiag()

    def _raise_other_integrity(*_args: object, **_kwargs: object) -> User:
        raise IntegrityError("INSERT ...", {}, _FakeOrig())

    monkeypatch.setattr("app.services.auth_service.user_repository.create", _raise_other_integrity)
    with pytest.raises(IntegrityError):
        auth_service.register_customer(
            db_session,
            RegisterCustomerRequest(
                full_name="Other Err",
                email="othererr@co.com",
                password="ValidPassword!1",
                invitation_code="ROLLBACK-2026",
            ),
        )
    assert db_session.get(CompanyInvitation, inv.id).used_count == 0  # type: ignore[union-attr]


def test_authenticate_user_all_roles_timing_and_status_checks(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify login across all 4 roles, dummy-hash verification, inactive denial, and rehash."""
    _patch_test_settings(monkeypatch, access_token_expire_minutes=30)
    active_company = Company(name="Active Client", is_active=True)
    inactive_company = Company(name="Inactive Client", is_active=False)
    db_session.add_all([active_company, inactive_company])
    db_session.flush()

    pw = "LoginPass!123"
    hashed = hash_password(pw)

    customer = user_repository.create(
        db_session,
        company_id=active_company.id,
        full_name="Customer One",
        email="cust@client.com",
        password_hash=hashed,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    agent = user_repository.create(
        db_session,
        company_id=None,
        full_name="Agent One",
        email="agent@nectar.com",
        password_hash=hashed,
        role=UserRole.SUPPORT_AGENT,
    )
    lead = user_repository.create(
        db_session,
        company_id=None,
        full_name="Lead One",
        email="lead@nectar.com",
        password_hash=hashed,
        role=UserRole.TEAM_LEAD,
    )
    admin = user_repository.create(
        db_session,
        company_id=None,
        full_name="Admin One",
        email="admin@nectar.com",
        password_hash=hashed,
        role=UserRole.ADMIN,
    )
    inactive_user = user_repository.create(
        db_session,
        company_id=None,
        full_name="Disabled Staff",
        email="disabled@nectar.com",
        password_hash=hashed,
        role=UserRole.SUPPORT_AGENT,
        is_active=False,
    )
    inactive_co_customer = user_repository.create(
        db_session,
        company_id=inactive_company.id,
        full_name="Locked Client",
        email="locked@inactive.com",
        password_hash=hashed,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    db_session.commit()

    # Successful logins across all 4 roles (case-insensitive email)
    for target_user, login_email in (
        (customer, "CUST@client.com"),
        (agent, "Agent@nectar.com"),
        (lead, "lead@nectar.com"),
        (admin, "ADMIN@NECTAR.COM"),
    ):
        auth_res = auth_service.authenticate_user(
            db_session,
            LoginRequest(email=login_email, password=pw),
        )
        assert auth_res.expires_in == 1800
        assert auth_res.user.id == target_user.id
        assert auth_res.user.role.value == target_user.role
        claims = decode_access_token(auth_res.access_token)
        assert claims.user_id == target_user.id
        assert claims.company_id == target_user.company_id

    # Unknown email must execute verify_password with fixed dummy hash before raising 401
    verify_calls: list[tuple[str, str]] = []
    real_verify = verify_password

    def _spy_verify(plain: str, stored: str) -> bool:
        verify_calls.append((plain, stored))
        return real_verify(plain, stored)

    monkeypatch.setattr("app.services.auth_service.verify_password", _spy_verify)
    with pytest.raises(UnauthorizedError) as unknown_exc:
        auth_service.authenticate_user(
            db_session,
            LoginRequest(email="nobody@nectar.com", password="AnyPassword!1"),
        )
    assert unknown_exc.value.status_code == 401
    assert len(verify_calls) == 1
    assert verify_calls[0][1] == auth_service._DUMMY_PASSWORD_HASH

    # Wrong password -> 401
    with pytest.raises(UnauthorizedError):
        auth_service.authenticate_user(
            db_session,
            LoginRequest(email="admin@nectar.com", password="WrongPassword!"),
        )

    # Deactivated user -> 401
    assert inactive_user.is_active is False
    with pytest.raises(UnauthorizedError):
        auth_service.authenticate_user(
            db_session,
            LoginRequest(email="disabled@nectar.com", password=pw),
        )

    # Customer of inactive company -> 403
    assert inactive_co_customer.company_id == inactive_company.id
    with pytest.raises(ForbiddenError) as co_exc:
        auth_service.authenticate_user(
            db_session,
            LoginRequest(email="locked@inactive.com", password=pw),
        )
    assert co_exc.value.status_code == 403
    assert co_exc.value.code == "INACTIVE_COMPANY"

    # Rehash trigger updates stored password_hash cleanly
    monkeypatch.setattr("app.services.auth_service.password_needs_rehash", lambda _h: True)
    old_hash = agent.password_hash
    auth_service.authenticate_user(
        db_session,
        LoginRequest(email="agent@nectar.com", password=pw),
    )
    db_session.expire_all()
    refreshed_agent = db_session.get(User, agent.id)
    assert refreshed_agent is not None
    assert refreshed_agent.password_hash != old_hash
    assert verify_password(pw, refreshed_agent.password_hash) is True


def test_get_authenticated_user_enforces_live_db_state(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify JWT resolution loads DB user/company and rejects stale or disabled accounts."""
    _patch_test_settings(monkeypatch)
    company = Company(name="Live Check Co", is_active=True)
    other_company = Company(name="Other Live Co", is_active=True)
    db_session.add_all([company, other_company])
    db_session.flush()

    customer = user_repository.create(
        db_session,
        company_id=company.id,
        full_name="Live Customer",
        email="live@co.com",
        password_hash=hash_password("LivePass!123"),
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    db_session.commit()

    token = create_access_token(
        user_id=customer.id,
        role=UserRole.CUSTOMER,
        company_id=company.id,
    )
    resolved = auth_service.get_authenticated_user(db_session, token)
    assert resolved.id == customer.id
    assert resolved.company is not None and resolved.company.id == company.id

    # Stale company_id in JWT must be rejected even if token signature is valid
    stale_company_token = create_access_token(
        user_id=customer.id,
        role=UserRole.CUSTOMER,
        company_id=other_company.id,
    )
    with pytest.raises(UnauthorizedError):
        auth_service.get_authenticated_user(db_session, stale_company_token)

    # Stale role in JWT must be rejected
    stale_role_token = create_access_token(
        user_id=customer.id,
        role=UserRole.ADMIN,
        company_id=company.id,
    )
    with pytest.raises(UnauthorizedError):
        auth_service.get_authenticated_user(db_session, stale_role_token)

    # Deactivating company causes immediate 403 on live token resolution
    company.is_active = False
    db_session.commit()
    with pytest.raises(ForbiddenError) as co_exc:
        auth_service.get_authenticated_user(db_session, token)
    assert co_exc.value.status_code == 403

    # Deactivating user causes immediate 401 even with valid unexpired JWT
    company.is_active = True
    customer.is_active = False
    db_session.commit()
    with pytest.raises(UnauthorizedError):
        auth_service.get_authenticated_user(db_session, token)

    # Nonexistent user id inside valid JWT -> 401
    ghost_token = create_access_token(
        user_id=999_999_999,
        role=UserRole.ADMIN,
        company_id=None,
    )
    with pytest.raises(UnauthorizedError):
        auth_service.get_authenticated_user(db_session, ghost_token)

    # Invalid JWT -> InvalidTokenError (401)
    with pytest.raises(InvalidTokenError):
        auth_service.get_authenticated_user(db_session, "not.a.jwt")


def test_dummy_password_hash_is_valid_argon2id() -> None:
    """Verify _DUMMY_PASSWORD_HASH parses cleanly as Argon2id and raises VerifyMismatchError."""
    assert auth_service._DUMMY_PASSWORD_HASH.startswith("$argon2id$")
    hasher = PasswordHasher(type=Type.ID)
    with pytest.raises(VerifyMismatchError):
        hasher.verify(auth_service._DUMMY_PASSWORD_HASH, "deliberately-wrong-candidate-123")


def test_registration_integrity_error_mapping() -> None:
    """Verify _map_registration_integrity_error maps known DB constraints and ignores others."""

    def _make_integrity_error(name: str | None) -> IntegrityError:
        class _FakeDiag:
            constraint_name = name

        class _FakeOrig(Exception):
            diag = _FakeDiag()

        return IntegrityError("INSERT ...", {}, _FakeOrig())

    for dup_constraint in (
        "uq_users_email_lower",
        "uq_contacts_company_email_lower",
        "uq_contacts_user_id",
    ):
        mapped = auth_service._map_registration_integrity_error(
            _make_integrity_error(dup_constraint)
        )
        assert isinstance(mapped, ConflictError)
        assert mapped.status_code == 409

    usage_mapped = auth_service._map_registration_integrity_error(
        _make_integrity_error("chk_invitation_usage")
    )
    assert isinstance(usage_mapped, BadRequestError)
    assert usage_mapped.status_code == 400
    assert usage_mapped.code == "INVALID_INVITATION"

    assert (
        auth_service._map_registration_integrity_error(
            _make_integrity_error("chk_unknown_constraint")
        )
        is None
    )
    assert (
        auth_service._map_registration_integrity_error(_make_integrity_error(None))
        is None
    )
