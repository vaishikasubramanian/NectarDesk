"""End-to-end API integration tests for Stage 3 Forgot Password and Password Reset routes."""

from __future__ import annotations

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
import threading
from urllib.parse import parse_qs, urlparse
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.core.config import Settings
from app.core.rate_limit import password_reset_rate_limiter
from app.core.security import (
    create_access_token,
    generate_password_reset_token,
    hash_invitation_code,
    hash_password,
    hash_password_reset_token,
)
from app.main import app, create_app
from app.models import Company, CompanyInvitation, Contact, PasswordResetToken, User, UserRole
from app.repositories import password_reset_repository, user_repository
from app.services import email_service

TEST_SECRET_KEY = "api-reset-jwt-secret-key-at-least-48-characters-001"
TEST_PEPPER = "api-reset-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


@pytest.fixture(autouse=True)
def _reset_rate_limiter() -> Generator[None, None, None]:
    """Ensure sliding-window rate limiter state does not leak across API tests."""
    password_reset_rate_limiter.reset()
    yield
    password_reset_rate_limiter.reset()


def _patch_reset_api_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    rate_limit_requests: int = 10,
    rate_limit_window_seconds: int = 600,
    expire_minutes: int = 30,
) -> Settings:
    """Provide isolated Settings without reading .env or enabling background scheduler."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_PEPPER,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        FRONTEND_BASE_URL="http://localhost:5173",
        PASSWORD_RESET_TOKEN_EXPIRE_MINUTES=expire_minutes,
        PASSWORD_RESET_RATE_LIMIT_REQUESTS=rate_limit_requests,
        PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS=rate_limit_window_seconds,
        SCHEDULER_ENABLED=False,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.email_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield a TestClient wired to savepoint-isolated db_session and isolated test settings."""
    _patch_reset_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _extract_reset_token(reset_link: str) -> str:
    """Extract the raw single-use reset token from the emailed reset URL."""
    parsed = urlparse(reset_link)
    return parse_qs(parsed.query)["token"][0]


def _capture_sent_emails(
    monkeypatch: pytest.MonkeyPatch,
) -> list[dict[str, str]]:
    """Capture outbound password reset email dispatches without connecting to SMTP."""
    sent: list[dict[str, str]] = []

    def _fake_send(*, to_email: str, reset_link: str, expire_minutes: int) -> None:
        sent.append(
            {
                "to_email": to_email,
                "reset_link": reset_link,
                "expire_minutes": str(expire_minutes),
                "token": _extract_reset_token(reset_link),
            }
        )

    monkeypatch.setattr(email_service, "send_password_reset_email", _fake_send)
    return sent


def _seed_all_role_accounts(
    db: Session,
    password: str = "OldSecret!123",
) -> tuple[Company, Company, dict[str, User]]:
    """Seed active accounts across all 4 roles plus inactive user and inactive-company user."""
    active_company = Company(name="Reset API Active Co", is_active=True)
    inactive_company = Company(name="Reset API Inactive Co", is_active=False)
    db.add_all([active_company, inactive_company])
    db.flush()

    pw_hash = hash_password(password)
    users = {
        "customer": user_repository.create(
            db,
            company_id=active_company.id,
            full_name="Customer Reset",
            email="customer.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        ),
        "agent": user_repository.create(
            db,
            company_id=None,
            full_name="Agent Reset",
            email="agent.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_available_for_assignment=True,
        ),
        "lead": user_repository.create(
            db,
            company_id=None,
            full_name="Lead Reset",
            email="lead.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.TEAM_LEAD,
            is_available_for_assignment=False,
        ),
        "admin": user_repository.create(
            db,
            company_id=None,
            full_name="Admin Reset",
            email="admin.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        ),
        "inactive_user": user_repository.create(
            db,
            company_id=None,
            full_name="Inactive User",
            email="inactive.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=False,
            is_available_for_assignment=False,
        ),
        "inactive_company_customer": user_repository.create(
            db,
            company_id=inactive_company.id,
            full_name="Inactive Co Customer",
            email="inactive.co.reset@example.com",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        ),
    }
    db.commit()
    return active_company, inactive_company, users


def test_openapi_documents_password_reset_routes_and_auth_scheme(
    api_client: TestClient,
) -> None:
    """Verify the three new password-reset routes appear in OpenAPI alongside existing auth."""
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]

    for path in (
        "/api/v1/auth/register",
        "/api/v1/auth/login",
        "/api/v1/auth/me",
        "/api/v1/auth/forgot-password",
        "/api/v1/auth/reset-password/validate",
        "/api/v1/auth/reset-password",
    ):
        assert path in paths

    assert "post" in paths["/api/v1/auth/forgot-password"]
    assert "requestBody" in paths["/api/v1/auth/forgot-password"]["post"]
    assert "post" in paths["/api/v1/auth/reset-password/validate"]
    assert "post" in paths["/api/v1/auth/reset-password"]
    assert "HTTPBearer" in spec["components"]["securitySchemes"]


@pytest.mark.parametrize("role_key", ["customer", "agent", "lead", "admin"])
def test_full_password_reset_flow_works_for_all_roles_and_invalidates_prior_jwts(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    role_key: str,
) -> None:
    """Every role can request, validate, and complete a password reset, invalidating older JWTs."""
    sent = _capture_sent_emails(monkeypatch)
    _, _, users = _seed_all_role_accounts(db_session, password="OldPassword!123")
    target = users[role_key]
    original_role = target.role
    original_company_id = target.company_id
    original_active = target.is_active
    original_available = target.is_available_for_assignment

    # Sign in before reset to obtain a pre-reset JWT.
    pre_login = api_client.post(
        "/api/v1/auth/login",
        json={"email": target.email, "password": "OldPassword!123"},
    )
    assert pre_login.status_code == 200
    old_jwt = pre_login.json()["access_token"]
    assert (
        api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_jwt}"}).status_code
        == 200
    )

    # 1. Request password reset (mixed case/whitespace email normalized cleanly).
    forgot_resp = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": f"  {target.email.upper()}  "},
    )
    assert forgot_resp.status_code == 200
    forgot_body = forgot_resp.json()
    assert "If an active account exists" in forgot_body["message"]
    assert len(sent) == 1
    raw_token = sent[0]["token"]
    assert raw_token not in json.dumps(forgot_body)

    # Token stored in DB must be hashed, never raw plaintext.
    stored_token = db_session.scalar(
        select(PasswordResetToken).where(PasswordResetToken.user_id == target.id)
    )
    assert stored_token is not None
    assert stored_token.token_hash == hash_password_reset_token(raw_token)
    assert stored_token.token_hash != raw_token
    assert stored_token.used_at is None

    # 2. Validate token before submitting new password.
    validate_resp = api_client.post(
        "/api/v1/auth/reset-password/validate",
        json={"token": raw_token},
    )
    assert validate_resp.status_code == 200
    validate_body = validate_resp.json()
    assert validate_body["valid"] is True
    assert validate_body["expires_at"] is not None
    assert raw_token not in json.dumps(validate_body)

    # Token must remain unconsumed after validation.
    db_session.refresh(stored_token)
    assert stored_token.used_at is None

    # 3. Complete password reset.
    new_password = "NewPassword!987"
    reset_resp = api_client.post(
        "/api/v1/auth/reset-password",
        json={
            "token": raw_token,
            "new_password": new_password,
            "confirm_password": new_password,
        },
    )
    assert reset_resp.status_code == 200
    reset_body = reset_resp.json()
    assert "password has been reset" in reset_body["message"].lower()
    assert raw_token not in json.dumps(reset_body)
    assert new_password not in json.dumps(reset_body)

    # 4. Pre-reset JWT must immediately fail with 401 INVALID_TOKEN because token_version incremented.
    stale_me = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {old_jwt}"},
    )
    assert stale_me.status_code == 401
    assert stale_me.json()["error"]["code"] == "INVALID_TOKEN"

    # 5. Reusing or re-validating the consumed token must fail with 400.
    assert (
        api_client.post("/api/v1/auth/reset-password/validate", json={"token": raw_token}).status_code
        == 400
    )
    assert (
        api_client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": raw_token,
                "new_password": "AnotherPassword!1",
                "confirm_password": "AnotherPassword!1",
            },
        ).status_code
        == 400
    )

    # 6. Old password fails, new password succeeds, and role/flags remain intact.
    assert (
        api_client.post(
            "/api/v1/auth/login",
            json={"email": target.email, "password": "OldPassword!123"},
        ).status_code
        == 401
    )
    new_login = api_client.post(
        "/api/v1/auth/login",
        json={"email": target.email, "password": new_password},
    )
    assert new_login.status_code == 200
    new_jwt = new_login.json()["access_token"]
    me_resp = api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_jwt}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == target.email

    db_session.refresh(target)
    assert target.role == original_role
    assert target.company_id == original_company_id
    assert target.is_active == original_active
    assert target.is_available_for_assignment == original_available
    assert target.token_version == 2


def test_forgot_password_returns_identical_generic_response_for_unknown_and_ineligible_accounts(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown emails, inactive users, and inactive-company Customers leak zero account state."""
    sent = _capture_sent_emails(monkeypatch)
    _, _, users = _seed_all_role_accounts(db_session)

    eligible_resp = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": users["agent"].email},
    )
    unknown_resp = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": "nobody@example.com"},
    )
    inactive_user_resp = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": users["inactive_user"].email},
    )
    inactive_co_resp = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": users["inactive_company_customer"].email},
    )

    for resp in (eligible_resp, unknown_resp, inactive_user_resp, inactive_co_resp):
        assert resp.status_code == 200
        assert resp.json() == eligible_resp.json()

    # Only the active eligible user triggered an outbound email and DB token.
    assert len(sent) == 1
    assert sent[0]["to_email"] == users["agent"].email
    assert db_session.scalar(
        select(PasswordResetToken).where(PasswordResetToken.user_id == users["inactive_user"].id)
    ) is None
    assert db_session.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == users["inactive_company_customer"].id
        )
    ) is None


def test_validate_and_reset_reject_invalid_expired_superseded_and_ineligible_tokens(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Invalid, expired, superseded, and disabled-account tokens return 400 without mutating user."""
    sent = _capture_sent_emails(monkeypatch)
    _, inactive_co, users = _seed_all_role_accounts(db_session, password="KeepThis!123")
    agent = users["agent"]

    # Unknown token.
    unknown_raw = generate_password_reset_token()
    for path, body in (
        ("/api/v1/auth/reset-password/validate", {"token": unknown_raw}),
        (
            "/api/v1/auth/reset-password",
            {
                "token": unknown_raw,
                "new_password": "Changed!1234",
                "confirm_password": "Changed!1234",
            },
        ),
    ):
        resp = api_client.post(path, json=body)
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "INVALID_OR_EXPIRED_RESET_TOKEN"

    # Expired token seeded directly in DB (expires_at > created_at, both in the past).
    expired_raw = generate_password_reset_token()
    past_now = datetime.now(UTC)
    password_reset_repository.create(
        db_session,
        user_id=agent.id,
        token_hash=hash_password_reset_token(expired_raw),
        expires_at=past_now - timedelta(minutes=1),
        created_at=past_now - timedelta(minutes=31),
    )
    db_session.commit()

    exp_val = api_client.post("/api/v1/auth/reset-password/validate", json={"token": expired_raw})
    assert exp_val.status_code == 400
    assert exp_val.json()["error"]["code"] == "INVALID_OR_EXPIRED_RESET_TOKEN"

    exp_res = api_client.post(
        "/api/v1/auth/reset-password",
        json={
            "token": expired_raw,
            "new_password": "Changed!1234",
            "confirm_password": "Changed!1234",
        },
    )
    assert exp_res.status_code == 400
    assert exp_res.json()["error"]["code"] == "INVALID_OR_EXPIRED_RESET_TOKEN"

    # Superseded token: issuing a second reset invalidates the first one.
    assert (
        api_client.post("/api/v1/auth/forgot-password", json={"email": agent.email}).status_code
        == 200
    )
    assert (
        api_client.post("/api/v1/auth/forgot-password", json={"email": agent.email}).status_code
        == 200
    )
    assert len(sent) == 2
    first_token, second_token = sent[0]["token"], sent[1]["token"]
    assert (
        api_client.post("/api/v1/auth/reset-password/validate", json={"token": first_token}).status_code
        == 400
    )
    assert (
        api_client.post(
            "/api/v1/auth/reset-password/validate", json={"token": second_token}
        ).status_code
        == 200
    )

    # Inactive user / inactive company even with an unconsumed unexpired token.
    inactive_user_raw = generate_password_reset_token()
    password_reset_repository.create(
        db_session,
        user_id=users["inactive_user"].id,
        token_hash=hash_password_reset_token(inactive_user_raw),
        expires_at=datetime.now(UTC) + timedelta(minutes=20),
    )
    inactive_co_raw = generate_password_reset_token()
    password_reset_repository.create(
        db_session,
        user_id=users["inactive_company_customer"].id,
        token_hash=hash_password_reset_token(inactive_co_raw),
        expires_at=datetime.now(UTC) + timedelta(minutes=20),
    )
    db_session.commit()

    assert inactive_co.is_active is False
    for blocked_token in (inactive_user_raw, inactive_co_raw):
        assert (
            api_client.post(
                "/api/v1/auth/reset-password/validate", json={"token": blocked_token}
            ).status_code
            == 400
        )
        assert (
            api_client.post(
                "/api/v1/auth/reset-password",
                json={
                    "token": blocked_token,
                    "new_password": "Blocked!1234",
                    "confirm_password": "Blocked!1234",
                },
            ).status_code
            == 400
        )

    # Agent's original password must still work.
    assert (
        api_client.post(
            "/api/v1/auth/login",
            json={"email": agent.email, "password": "KeepThis!123"},
        ).status_code
        == 200
    )


def test_reset_password_payload_validation_errors(api_client: TestClient) -> None:
    """Verify Pydantic validation rejects weak, mismatched, whitespace, oversized, or extra fields."""
    raw = generate_password_reset_token()

    invalid_payloads = [
        {"token": raw, "new_password": "short", "confirm_password": "short"},
        {"token": raw, "new_password": "            ", "confirm_password": "            "},
        {"token": raw, "new_password": "ValidPassword!1", "confirm_password": "DifferentPassword!1"},
        {"token": raw, "new_password": "A" * 129, "confirm_password": "A" * 129},
        {
            "token": raw,
            "new_password": "ValidPassword!1",
            "confirm_password": "ValidPassword!1",
            "role": "Admin",
        },
        {"token": "   ", "new_password": "ValidPassword!1", "confirm_password": "ValidPassword!1"},
    ]
    for payload in invalid_payloads:
        resp = api_client.post("/api/v1/auth/reset-password", json=payload)
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"

    assert (
        api_client.post("/api/v1/auth/forgot-password", json={"email": "not-an-email"}).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": "user@example.com", "extra": True},
        ).status_code
        == 422
    )
    assert (
        api_client.post(
            "/api/v1/auth/reset-password/validate",
            json={"token": "   "},
        ).status_code
        == 422
    )


def test_forgot_password_email_delivery_failure_leaves_zero_usable_tokens(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If outbound email delivery fails, transaction rolls back and caller still gets generic 200."""
    _, _, users = _seed_all_role_accounts(db_session)
    agent = users["agent"]

    def _boom(*, to_email: str, reset_link: str, expire_minutes: int) -> None:
        raise email_service.EmailDeliveryError("SMTP relay unreachable")

    monkeypatch.setattr(email_service, "send_password_reset_email", _boom)

    resp = api_client.post("/api/v1/auth/forgot-password", json={"email": agent.email})
    assert resp.status_code == 200
    assert "If an active account exists" in resp.json()["message"]

    tokens = list(
        db_session.scalars(
            select(PasswordResetToken).where(PasswordResetToken.user_id == agent.id)
        )
    )
    assert tokens == []


def test_password_reset_endpoints_enforce_rate_limits_with_retry_after(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HTTP 429 and Retry-After headers on both /forgot-password and reset token routes."""
    _patch_reset_api_settings(monkeypatch, rate_limit_requests=2, rate_limit_window_seconds=600)
    _capture_sent_emails(monkeypatch)
    _, _, users = _seed_all_role_accounts(db_session)

    # Per-email + per-IP limit of 2 on forgot-password: 3rd request hits 429.
    assert (
        api_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": users["customer"].email},
        ).status_code
        == 200
    )
    assert (
        api_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": users["customer"].email},
        ).status_code
        == 200
    )
    throttled_forgot = api_client.post(
        "/api/v1/auth/forgot-password",
        json={"email": users["customer"].email},
    )
    assert throttled_forgot.status_code == 429
    assert throttled_forgot.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled_forgot.headers["Retry-After"]) >= 1

    # Reset token validation/submission bucket has limit max(2 * 2, 10) == 10 per IP.
    sample_token = generate_password_reset_token()
    for _ in range(10):
        resp = api_client.post(
            "/api/v1/auth/reset-password/validate",
            json={"token": sample_token},
        )
        assert resp.status_code == 400

    throttled_validate = api_client.post(
        "/api/v1/auth/reset-password/validate",
        json={"token": sample_token},
    )
    assert throttled_validate.status_code == 429
    assert throttled_validate.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled_validate.headers["Retry-After"]) >= 1

    throttled_submit = api_client.post(
        "/api/v1/auth/reset-password",
        json={
            "token": sample_token,
            "new_password": "ValidPassword!1",
            "confirm_password": "ValidPassword!1",
        },
    )
    assert throttled_submit.status_code == 429
    assert throttled_submit.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled_submit.headers["Retry-After"]) >= 1


def test_existing_invitation_registration_login_and_rbac_remain_intact(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Confirm invitation registration, login, and JWT issuance continue working with token_version."""
    company = Company(name="Intact Co", is_active=True)
    db_session.add(company)
    db_session.flush()

    invitation = CompanyInvitation(
        company_id=company.id,
        code_hash=hash_invitation_code("INTACT-INVITE-001"),
        label="Intact",
        max_uses=2,
        is_active=True,
    )
    db_session.add(invitation)
    db_session.commit()

    reg = api_client.post(
        "/api/v1/auth/register",
        json={
            "invitation_code": "INTACT-INVITE-001",
            "full_name": "Fresh Customer",
            "email": "fresh.customer@example.com",
            "password": "FreshPassword!123",
        },
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    assert reg.json()["user"]["role"] == "Customer"

    me = api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "fresh.customer@example.com"

    # Admin-only route remains forbidden for Customer JWT.
    forbidden = api_client.get("/api/v1/users", headers={"Authorization": f"Bearer {token}"})
    assert forbidden.status_code == 403

    # Manually crafted token with wrong token_version is rejected.
    bad_ver_token = create_access_token(
        user_id=reg.json()["user"]["id"],
        role=UserRole.CUSTOMER,
        company_id=company.id,
        token_version=99,
    )
    assert (
        api_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {bad_ver_token}"}).status_code
        == 401
    )


def test_concurrent_reset_password_api_requests_allow_only_single_winner(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two simultaneous HTTP POST /reset-password requests serialize; only one succeeds."""
    _patch_reset_api_settings(monkeypatch, rate_limit_requests=20, rate_limit_window_seconds=600)
    SessionFactory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)

    tag = uuid.uuid4().hex[:8]
    user_email = f"concurrent.api.reset.{tag}@example.com"
    raw_token = generate_password_reset_token()
    created_user_id: int | None = None

    setup_db = SessionFactory()
    try:
        db_name = setup_db.execute(text("SELECT current_database()")).scalar_one()
        assert db_name == "nectardesk_test_db"

        user = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Concurrent API User",
            email=user_email,
            password_hash=hash_password("InitialPass!123"),
            role=UserRole.SUPPORT_AGENT,
            is_available_for_assignment=False,
        )
        password_reset_repository.create(
            setup_db,
            user_id=user.id,
            token_hash=hash_password_reset_token(raw_token),
            expires_at=datetime.now(UTC) + timedelta(minutes=30),
        )
        setup_db.commit()
        created_user_id = user.id
    finally:
        setup_db.close()

    pre_token = create_access_token(
        user_id=created_user_id,
        role=UserRole.SUPPORT_AGENT,
        company_id=None,
        token_version=1,
    )

    isolated_app = create_app()

    def _override_thread_db() -> Generator[Session, None, None]:
        session = SessionFactory()
        try:
            assert session.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
            yield session
        finally:
            session.close()

    isolated_app.dependency_overrides[get_db] = _override_thread_db
    barrier = threading.Barrier(2, timeout=10)

    def _submit_reset(new_password: str) -> tuple[int, dict[str, object]]:
        client = TestClient(isolated_app)
        barrier.wait()
        resp = client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": raw_token,
                "new_password": new_password,
                "confirm_password": new_password,
            },
        )
        return resp.status_code, resp.json()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_submit_reset, "WinnerPass!111")
            f2 = pool.submit(_submit_reset, "RunnerUpPass!222")
            r1 = f1.result(timeout=15)
            r2 = f2.result(timeout=15)

        statuses = sorted([r1[0], r2[0]])
        assert statuses == [200, 400]

        winner_pw = "WinnerPass!111" if r1[0] == 200 else "RunnerUpPass!222"
        loser_body = r2[1] if r1[0] == 200 else r1[1]
        assert loser_body["error"]["code"] == "INVALID_OR_EXPIRED_RESET_TOKEN"  # type: ignore[index]

        verify_client = TestClient(isolated_app)
        assert (
            verify_client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {pre_token}"},
            ).status_code
            == 401
        )
        assert (
            verify_client.post(
                "/api/v1/auth/login",
                json={"email": user_email, "password": winner_pw},
            ).status_code
            == 200
        )

        check_db = SessionFactory()
        try:
            refreshed_user = check_db.get(User, created_user_id)
            assert refreshed_user is not None
            assert refreshed_user.token_version == 2
        finally:
            check_db.close()
    finally:
        isolated_app.dependency_overrides.clear()
        cleanup_db = SessionFactory()
        try:
            if created_user_id is not None:
                cleanup_db.execute(
                    text("DELETE FROM password_reset_tokens WHERE user_id = :uid"),
                    {"uid": created_user_id},
                )
                cleanup_db.execute(
                    text("DELETE FROM users WHERE id = :uid"),
                    {"uid": created_user_id},
                )
                cleanup_db.commit()
        finally:
            cleanup_db.close()
