"""End-to-end API and RBAC integration tests for Module 2 Stage 2.3."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy.orm import Session

from app.api.deps import (
    get_db,
    require_admin,
    require_customer,
    require_lead_or_admin,
    require_staff,
)
from app.core.config import Settings
from app.core.exceptions import register_exception_handlers
from app.core.security import JWT_ALGORITHM, create_access_token, hash_invitation_code, hash_password
from app.main import app, create_app
from app.models import Company, CompanyInvitation, Contact, User, UserRole
from app.repositories import user_repository

TEST_SECRET_KEY = "api-test-jwt-secret-key-at-least-48-characters-long-001"
TEST_ALT_SECRET_KEY = "api-test-jwt-secret-key-at-least-48-characters-long-002"
TEST_INVITATION_PEPPER = "api-test-invitation-pepper-at-least-48-characters-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_api_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    secret_key: str | None = TEST_SECRET_KEY,
    invitation_pepper: str | None = TEST_INVITATION_PEPPER,
    database_url: str = TEST_DUMMY_DB_URL,
) -> Settings:
    """Provide isolated test Settings across app, security, and auth_service without reading .env."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=database_url,
        TEST_DATABASE_URL=database_url,
        SECRET_KEY=secret_key,
        INVITATION_PEPPER=invitation_pepper,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient wired to savepoint-isolated db_session and test secrets."""
    _patch_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _seed_invitation(
    db: Session,
    *,
    company_name: str,
    plain_code: str,
    company_active: bool = True,
    invitation_active: bool = True,
    max_uses: int | None = None,
    expires_at: datetime | None = None,
) -> tuple[Company, CompanyInvitation]:
    """Create and savepoint-commit a Company and hashed CompanyInvitation."""
    company = Company(name=company_name, is_active=company_active)
    db.add(company)
    db.flush()

    invitation = CompanyInvitation(
        company_id=company.id,
        code_hash=hash_invitation_code(plain_code),
        label=f"{company_name} Invite",
        max_uses=max_uses,
        expires_at=expires_at,
        is_active=invitation_active,
    )
    db.add(invitation)
    db.commit()
    return company, invitation


def _seed_users_for_all_roles(db: Session, password: str = "ApiPass!123") -> dict[str, User]:
    """Seed active users for all four roles plus disabled-user and inactive-company fixtures."""
    active_co = Company(name="API Active Client", is_active=True)
    inactive_co = Company(name="API Inactive Client", is_active=False)
    db.add_all([active_co, inactive_co])
    db.flush()

    pw_hash = hash_password(password)
    users = {
        "customer": user_repository.create(
            db,
            company_id=active_co.id,
            full_name="API Customer",
            email="customer@api.com",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        ),
        "agent": user_repository.create(
            db,
            company_id=None,
            full_name="API Agent",
            email="agent@api.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
        ),
        "lead": user_repository.create(
            db,
            company_id=None,
            full_name="API Lead",
            email="lead@api.com",
            password_hash=pw_hash,
            role=UserRole.TEAM_LEAD,
        ),
        "admin": user_repository.create(
            db,
            company_id=None,
            full_name="API Admin",
            email="admin@api.com",
            password_hash=pw_hash,
            role=UserRole.ADMIN,
        ),
        "inactive_user": user_repository.create(
            db,
            company_id=None,
            full_name="API Disabled User",
            email="disabled@api.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=False,
        ),
        "inactive_co_customer": user_repository.create(
            db,
            company_id=inactive_co.id,
            full_name="API Locked Customer",
            email="locked@api.com",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        ),
    }
    db.commit()
    return users


def test_register_api_success_and_validation_errors(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify /api/v1/auth/register returns 201 on valid code and proper error codes on invalid inputs."""
    company, one_time_inv = _seed_invitation(
        db_session,
        company_name="Register Co",
        plain_code="REG-ONE-2026",
        max_uses=1,
    )
    _, expired_inv = _seed_invitation(
        db_session,
        company_name="Expired Co",
        plain_code="REG-EXPIRED",
        expires_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    _, revoked_inv = _seed_invitation(
        db_session,
        company_name="Revoked Co",
        plain_code="REG-REVOKED",
        invitation_active=False,
    )
    _, inactive_co_inv = _seed_invitation(
        db_session,
        company_name="Inactive Co",
        plain_code="REG-INACTIVE-CO",
        company_active=False,
    )
    _, reusable_inv = _seed_invitation(
        db_session,
        company_name="Reusable Co",
        plain_code="REG-REUSE-2026",
    )
    dormant_contact = Contact(
        company_id=reusable_inv.company_id,
        user_id=None,
        full_name="Dormant API Contact",
        email="dormant@reuse.com",
        is_active=False,
    )
    db_session.add(dormant_contact)
    db_session.commit()

    # 1. Successful registration returns 201, Customer role, safe UserResponse, and valid JWT
    res = api_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "  Alice Register  ",
            "email": "Alice.Reg@Register.com",
            "password": "StrongApiPassword!1",
            "invitation_code": "  reg-one-2026  ",
        },
    )
    assert res.status_code == 201
    body = res.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 3600
    assert body["user"]["role"] == UserRole.CUSTOMER.value
    assert body["user"]["company_id"] == company.id
    assert body["user"]["email"] == "alice.reg@register.com"
    assert "password_hash" not in body["user"]
    assert "password_hash" not in res.text

    me_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me_res.status_code == 200
    assert me_res.json()["id"] == body["user"]["id"]
    assert one_time_inv.id is not None

    # 2. Exhausted, nonexistent, expired, revoked, and inactive-company codes all return 400
    for bad_code in (
        "REG-ONE-2026",
        "NONEXISTENT-CODE",
        "REG-EXPIRED",
        "REG-REVOKED",
        "REG-INACTIVE-CO",
    ):
        err_res = api_client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Bad Invite",
                "email": "badinvite@test.com",
                "password": "StrongApiPassword!1",
                "invitation_code": bad_code,
            },
        )
        assert err_res.status_code == 400
        assert err_res.json()["error"]["code"] == "INVALID_INVITATION"
    assert expired_inv.id and revoked_inv.id and inactive_co_inv.id

    # 3. Duplicate email with valid invitation returns 409
    dup_res = api_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Dup User",
            "email": "ALICE.REG@REGISTER.COM",
            "password": "StrongApiPassword!1",
            "invitation_code": "REG-REUSE-2026",
        },
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "CONFLICT"

    # 4. Inactive CRM contact returns 403
    inactive_res = api_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Dormant User",
            "email": "dormant@reuse.com",
            "password": "StrongApiPassword!1",
            "invitation_code": "REG-REUSE-2026",
        },
    )
    assert inactive_res.status_code == 403
    assert inactive_res.json()["error"]["code"] == "INACTIVE_CONTACT"

    # 5. Client-supplied privileged role or company_id returns 422
    for extra_payload in (
        {"role": "Admin"},
        {"company_id": company.id},
    ):
        bad_schema = api_client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Privileged Attempt",
                "email": "priv@reuse.com",
                "password": "StrongApiPassword!1",
                "invitation_code": "REG-REUSE-2026",
                **extra_payload,
            },
        )
        assert bad_schema.status_code == 422
        assert bad_schema.json()["error"]["code"] == "VALIDATION_ERROR"


def test_login_api_all_roles_and_error_cases(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify /api/v1/auth/login across all 4 roles and invalid/inactive rejections."""
    pw = "ApiPass!123"
    users = _seed_users_for_all_roles(db_session, password=pw)

    for key, login_email in (
        ("customer", "CUSTOMER@API.COM"),
        ("agent", "Agent@Api.Com"),
        ("lead", "lead@api.com"),
        ("admin", "ADMIN@API.COM"),
    ):
        res = api_client.post(
            "/api/v1/auth/login",
            json={"email": login_email, "password": pw},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["token_type"] == "bearer"
        assert body["user"]["id"] == users[key].id
        assert body["user"]["role"] == users[key].role
        assert "password_hash" not in body["user"]
        assert "password_hash" not in res.text

    # Invalid password, unknown email, and deactivated user all return 401 with WWW-Authenticate
    for email_input, password_input in (
        ("admin@api.com", "WrongPass!123"),
        ("missing@api.com", pw),
        ("disabled@api.com", pw),
    ):
        err = api_client.post(
            "/api/v1/auth/login",
            json={"email": email_input, "password": password_input},
        )
        assert err.status_code == 401
        assert err.headers.get("www-authenticate") == "Bearer"
        assert err.json()["error"]["code"] == "UNAUTHORIZED"

    # Customer of inactive company returns 403
    locked_err = api_client.post(
        "/api/v1/auth/login",
        json={"email": "locked@api.com", "password": pw},
    )
    assert locked_err.status_code == 403
    assert locked_err.json()["error"]["code"] == "INACTIVE_COMPANY"


def test_auth_me_api_and_token_enforcement(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify /api/v1/auth/me for all 4 roles, malformed/expired JWTs, and live DB state checks."""
    pw = "ApiPass!123"
    users = _seed_users_for_all_roles(db_session, password=pw)

    # All 4 active roles can access /api/v1/auth/me
    tokens: dict[str, str] = {}
    for key in ("customer", "agent", "lead", "admin"):
        login_res = api_client.post(
            "/api/v1/auth/login",
            json={"email": users[key].email, "password": pw},
        )
        assert login_res.status_code == 200
        tokens[key] = login_res.json()["access_token"]

        me_res = api_client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {tokens[key]}"},
        )
        assert me_res.status_code == 200
        assert me_res.json()["id"] == users[key].id
        assert me_res.json()["role"] == users[key].role
        assert "password_hash" not in me_res.json()

    # Missing header, Basic auth, malformed JWT, wrong signature, and expired JWT -> 401
    wrong_sig_token = jwt.encode(
        {
            "sub": str(users["admin"].id),
            "role": UserRole.ADMIN.value,
            "company_id": None,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=15)).timestamp()),
        },
        TEST_ALT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    expired_token = jwt.encode(
        {
            "sub": str(users["admin"].id),
            "role": UserRole.ADMIN.value,
            "company_id": None,
            "iat": int((datetime.now(UTC) - timedelta(minutes=30)).timestamp()),
            "exp": int((datetime.now(UTC) - timedelta(minutes=5)).timestamp()),
        },
        TEST_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )

    for headers in (
        {},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer not.a.valid.jwt"},
        {"Authorization": f"Bearer {wrong_sig_token}"},
        {"Authorization": f"Bearer {expired_token}"},
    ):
        unauth = api_client.get("/api/v1/auth/me", headers=headers)
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Bearer"

    # Stale role claim in signed JWT -> rejected with 401
    stale_role_token = create_access_token(
        user_id=users["customer"].id,
        role=UserRole.ADMIN,
        company_id=users["customer"].company_id,
    )
    stale_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {stale_role_token}"},
    )
    assert stale_res.status_code == 401
    assert stale_res.headers.get("www-authenticate") == "Bearer"

    # Stale company_id claim in signed JWT -> rejected with 401
    other_company = Company(name="Another Co", is_active=True)
    db_session.add(other_company)
    db_session.commit()
    stale_company_token = create_access_token(
        user_id=users["customer"].id,
        role=UserRole.CUSTOMER,
        company_id=other_company.id,
    )
    stale_co_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {stale_company_token}"},
    )
    assert stale_co_res.status_code == 401
    assert stale_co_res.headers.get("www-authenticate") == "Bearer"

    # Deactivating Customer's company immediately triggers 403 on existing valid JWT
    customer_company = db_session.get(Company, users["customer"].company_id)
    assert customer_company is not None
    customer_company.is_active = False
    db_session.commit()

    co_disabled_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['customer']}"},
    )
    assert co_disabled_res.status_code == 403
    assert co_disabled_res.json()["error"]["code"] == "INACTIVE_COMPANY"

    # Deactivating an internal user immediately triggers 401 on existing valid JWT
    users["agent"].is_active = False
    db_session.commit()

    deactivated_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['agent']}"},
    )
    assert deactivated_res.status_code == 401
    assert deactivated_res.headers.get("www-authenticate") == "Bearer"


def test_rbac_role_dependencies_matrix(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify require_customer, require_staff, require_lead_or_admin, and require_admin."""
    _patch_api_settings(monkeypatch)
    users = _seed_users_for_all_roles(db_session)

    # Test-only FastAPI app with RBAC probe routes (never polluting production routes)
    rbac_app = FastAPI()
    register_exception_handlers(rbac_app)

    @rbac_app.get("/rbac/customer")
    def _customer_only(user: User = Depends(require_customer)) -> dict[str, str]:
        return {"role": user.role}

    @rbac_app.get("/rbac/staff")
    def _staff_only(user: User = Depends(require_staff)) -> dict[str, str]:
        return {"role": user.role}

    @rbac_app.get("/rbac/lead-or-admin")
    def _lead_or_admin_only(user: User = Depends(require_lead_or_admin)) -> dict[str, str]:
        return {"role": user.role}

    @rbac_app.get("/rbac/admin")
    def _admin_only(user: User = Depends(require_admin)) -> dict[str, str]:
        return {"role": user.role}

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    rbac_app.dependency_overrides[get_db] = _override_get_db

    tokens = {
        key: create_access_token(
            user_id=users[key].id,
            role=users[key].role,
            company_id=users[key].company_id,
        )
        for key in ("customer", "agent", "lead", "admin")
    }

    expected_matrix = {
        "/rbac/customer": {"customer": 200, "agent": 403, "lead": 403, "admin": 403},
        "/rbac/staff": {"customer": 403, "agent": 200, "lead": 200, "admin": 200},
        "/rbac/lead-or-admin": {"customer": 403, "agent": 403, "lead": 200, "admin": 200},
        "/rbac/admin": {"customer": 403, "agent": 403, "lead": 403, "admin": 200},
    }

    try:
        with TestClient(rbac_app) as client:
            # Unauthenticated access returns 401 with WWW-Authenticate
            no_auth = client.get("/rbac/admin")
            assert no_auth.status_code == 401
            assert no_auth.headers.get("www-authenticate") == "Bearer"

            for path, role_expectations in expected_matrix.items():
                for role_key, expected_status in role_expectations.items():
                    res = client.get(
                        path,
                        headers={"Authorization": f"Bearer {tokens[role_key]}"},
                    )
                    assert res.status_code == expected_status
                    if expected_status == 403:
                        assert res.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
                    else:
                        assert res.json()["role"] == users[role_key].role
    finally:
        rbac_app.dependency_overrides.clear()


def test_openapi_schema_documents_auth_and_bearer_scheme(api_client: TestClient) -> None:
    """Verify /openapi.json exposes all three auth endpoints and HTTPBearer security."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    schema = res.json()

    paths = schema["paths"]
    assert "post" in paths["/api/v1/auth/register"]
    assert "post" in paths["/api/v1/auth/login"]
    assert "get" in paths["/api/v1/auth/me"]

    schemes = schema["components"]["securitySchemes"]
    assert "HTTPBearer" in schemes
    assert schemes["HTTPBearer"]["type"] == "http"
    assert schemes["HTTPBearer"]["scheme"] == "bearer"


def test_app_creation_startup_validation_and_error_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify lazy create_app(), strict startup secret checks, and safe 500 error masking."""
    # 1. Invalid/unreachable DB URL must NOT fail create_app() (no eager DB connection)
    _patch_api_settings(monkeypatch, secret_key=None, invitation_pepper=None)
    lazy_app = create_app()
    assert lazy_app.title == "NectarDesk"

    # 2. Lifespan startup must fail when SECRET_KEY / INVITATION_PEPPER are invalid
    with pytest.raises(ValueError, match="SECRET_KEY"):
        with TestClient(lazy_app):
            pass

    _patch_api_settings(
        monkeypatch,
        secret_key=TEST_SECRET_KEY,
        invitation_pepper="CHANGE_ME_PLACEHOLDER_OVER_32_CHARACTERS",
    )
    with pytest.raises(ValueError, match="INVITATION_PEPPER"):
        with TestClient(create_app()):
            pass

    # 3. Unhandled server error through create_app() returns generic 500 without leaking secrets
    _patch_api_settings(monkeypatch)
    err_app = create_app()

    @err_app.get("/_test-unhandled-error")
    def _boom() -> None:
        raise RuntimeError(f"LEAK_GUARD_{TEST_SECRET_KEY}")

    client = TestClient(err_app, raise_server_exceptions=False)
    boom_res = client.get("/_test-unhandled-error")
    assert boom_res.status_code == 500
    assert boom_res.json() == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected internal server error occurred.",
            "details": None,
        }
    }
    assert "LEAK_GUARD" not in boom_res.text
    assert TEST_SECRET_KEY not in boom_res.text
