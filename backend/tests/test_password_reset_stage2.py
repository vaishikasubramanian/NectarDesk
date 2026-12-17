"""Stage 2 tests for password reset tokens, email service, rate limiting, JWT token_version, and cleanup."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import logging
import smtplib
import threading
from urllib.parse import parse_qs, urlparse

import jwt
from pydantic import ValidationError
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import BadRequestError, RateLimitError, UnauthorizedError
from app.core.rate_limit import (
    SlidingWindowRateLimiter,
    check_forgot_password_rate_limit,
    check_reset_token_rate_limit,
)
from app.core.security import (
    InvalidTokenError,
    JWT_ALGORITHM,
    create_access_token,
    decode_access_token,
    generate_password_reset_token,
    hash_password,
    hash_password_reset_token,
)
from app.models import Company, PasswordResetToken, User
from app.models.enums import UserRole
from app.repositories import password_reset_repository
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    ResetTokenValidateRequest,
)
from app.services import auth_service, email_service, scheduler_service

TEST_SECRET_KEY = "stage2-reset-jwt-secret-key-at-least-48-chars-001"
TEST_PEPPER = "stage2-reset-invitation-pepper-at-least-48-chars-01"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "SECRET_KEY": TEST_SECRET_KEY,
        "INVITATION_PEPPER": TEST_PEPPER,
        "FRONTEND_BASE_URL": "http://localhost:5173/",
        "PASSWORD_RESET_TOKEN_EXPIRE_MINUTES": 30,
        "PASSWORD_RESET_RATE_LIMIT_REQUESTS": 3,
        "PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS": 600,
        "EMAIL_BACKEND": "smtp",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": 1025,
        "SMTP_USERNAME": None,
        "SMTP_PASSWORD": None,
        "SMTP_USE_TLS": False,
        "SMTP_USE_SSL": False,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _extract_token_from_link(reset_link: str) -> str:
    parsed = urlparse(reset_link)
    return parse_qs(parsed.query)["token"][0]


def test_reset_token_helpers_and_jwt_token_version(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify CSPRNG token helpers, SHA-256 digests, and strict JWT token_version validation."""
    monkeypatch.setattr("app.core.security.get_settings", lambda: _make_settings())

    raw_1 = generate_password_reset_token()
    raw_2 = generate_password_reset_token()
    assert raw_1 != raw_2
    assert len(raw_1) >= 32

    digest_1 = hash_password_reset_token(raw_1)
    assert digest_1 == hash_password_reset_token(f"  {raw_1}  ")
    assert len(digest_1) == 64
    assert raw_1 not in digest_1

    with pytest.raises(ValueError):
        hash_password_reset_token("   ")

    token = create_access_token(
        user_id=7,
        role=UserRole.ADMIN,
        company_id=None,
        token_version=3,
    )
    decoded = decode_access_token(token)
    assert decoded.token_version == 3

    for bad_tv in (True, False, 0, -1, "3", 1.5, None):
        with pytest.raises(ValueError):
            create_access_token(
                user_id=7,
                role=UserRole.ADMIN,
                company_id=None,
                token_version=bad_tv,  # type: ignore[arg-type]
            )

    now_ts = int(datetime.now(UTC).timestamp())
    exp_ts = int((datetime.now(UTC) + timedelta(minutes=15)).timestamp())
    missing_tv_jwt = jwt.encode(
        {
            "sub": "7",
            "role": UserRole.ADMIN.value,
            "company_id": None,
            "iat": now_ts,
            "exp": exp_ts,
        },
        TEST_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(missing_tv_jwt)

    for bad_claim in (True, False, 0, -2, "2", 2.5, None):
        bad_tv_jwt = jwt.encode(
            {
                "sub": "7",
                "role": UserRole.ADMIN.value,
                "company_id": None,
                "token_version": bad_claim,
                "iat": now_ts,
                "exp": exp_ts,
            },
            TEST_SECRET_KEY,
            algorithm=JWT_ALGORITHM,
        )
        with pytest.raises(InvalidTokenError):
            decode_access_token(bad_tv_jwt)


def test_email_service_mailpit_tls_console_and_failures(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify Mailpit dev SMTP, TLS prod SMTP, safe console logging, and secret-free errors."""
    sent_messages: list[dict[str, object]] = []

    class _FakeSmtp:
        def __init__(self, host: str, port: int, timeout: int = 10, **_kwargs: object) -> None:
            self.record: dict[str, object] = {
                "host": host,
                "port": port,
                "timeout": timeout,
                "starttls": False,
                "login": None,
            }

        def __enter__(self) -> _FakeSmtp:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def ehlo(self) -> None:
            return None

        def starttls(self, **_kwargs: object) -> None:
            self.record["starttls"] = True

        def login(self, username: str, password: str) -> None:
            self.record["login"] = (username, password)

        def send_message(self, msg: object) -> None:
            self.record["message"] = msg
            sent_messages.append(self.record)

    # 1. Mailpit local dev (127.0.0.1:1025, no TLS, no login)
    monkeypatch.setattr("app.services.email_service.get_settings", lambda: _make_settings())
    monkeypatch.setattr(smtplib, "SMTP", _FakeSmtp)
    link = email_service.build_password_reset_link("RAW-SECRET-TOKEN-12345")
    assert link == "http://localhost:5173/reset-password?token=RAW-SECRET-TOKEN-12345"

    email_service.send_password_reset_email(
        to_email="user@example.com",
        reset_link=link,
        expire_minutes=30,
    )
    assert len(sent_messages) == 1
    assert sent_messages[0]["host"] == "127.0.0.1"
    assert sent_messages[0]["port"] == 1025
    assert sent_messages[0]["starttls"] is False
    assert sent_messages[0]["login"] is None
    assert "RAW-SECRET-TOKEN-12345" in sent_messages[0]["message"].as_string()

    # 2. Production STARTTLS SMTP with env credentials
    prod_settings = _make_settings(
        APP_ENV="production",
        SMTP_HOST="smtp.provider.example",
        SMTP_PORT=587,
        SMTP_USERNAME="smtp-user",
        SMTP_PASSWORD="super-secret-smtp-password",
        SMTP_USE_TLS=True,
    )
    monkeypatch.setattr("app.services.email_service.get_settings", lambda: prod_settings)
    email_service.send_password_reset_email(
        to_email="user@example.com",
        reset_link=link,
        expire_minutes=30,
    )
    assert len(sent_messages) == 2
    assert sent_messages[1]["starttls"] is True
    assert sent_messages[1]["login"] == ("smtp-user", "super-secret-smtp-password")

    # 3. Console backend logs safely without leaking raw token and rejects production
    monkeypatch.setattr(
        "app.services.email_service.get_settings",
        lambda: _make_settings(EMAIL_BACKEND="console"),
    )
    with caplog.at_level(logging.INFO):
        email_service.send_password_reset_email(
            to_email="user@example.com",
            reset_link=link,
            expire_minutes=30,
        )
    assert "RAW-SECRET-TOKEN-12345" not in caplog.text

    monkeypatch.setattr(
        "app.services.email_service.get_settings",
        lambda: _make_settings(APP_ENV="production", EMAIL_BACKEND="console"),
    )
    with pytest.raises(email_service.EmailDeliveryError):
        email_service.send_password_reset_email(
            to_email="user@example.com",
            reset_link=link,
            expire_minutes=30,
        )

    # 4. SMTP errors wrap cleanly without exposing SMTP password or token
    class _FailingSmtp(_FakeSmtp):
        def send_message(self, msg: object) -> None:
            raise smtplib.SMTPException("relay unreachable")

    monkeypatch.setattr("app.services.email_service.get_settings", lambda: prod_settings)
    monkeypatch.setattr(smtplib, "SMTP", _FailingSmtp)
    with pytest.raises(email_service.EmailDeliveryError) as exc_info:
        email_service.send_password_reset_email(
            to_email="user@example.com",
            reset_link=link,
            expire_minutes=30,
        )
    assert "super-secret-smtp-password" not in str(exc_info.value)
    assert "RAW-SECRET-TOKEN-12345" not in str(exc_info.value)


def test_rate_limiter_sliding_window_and_schemas(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify sliding-window rate limits (429 + Retry-After) and reset schema validation."""
    monkeypatch.setattr("app.core.rate_limit.get_settings", lambda: _make_settings())
    limiter = SlidingWindowRateLimiter()

    for idx in range(3):
        check_forgot_password_rate_limit(
            client_ip="10.0.0.1",
            normalized_email=f"user{idx}@example.com",
            limiter=limiter,
            now=100.0 + idx,
        )
    with pytest.raises(RateLimitError) as ip_exc:
        check_forgot_password_rate_limit(
            client_ip="10.0.0.1",
            normalized_email="user99@example.com",
            limiter=limiter,
            now=103.0,
        )
    assert ip_exc.value.status_code == 429
    assert int(ip_exc.value.headers["Retry-After"]) >= 1

    # Targeted email rate limit triggers across distinct IPs
    for idx in range(3):
        check_forgot_password_rate_limit(
            client_ip=f"10.0.1.{idx}",
            normalized_email="victim@example.com",
            limiter=limiter,
            now=200.0,
        )
    with pytest.raises(RateLimitError):
        check_forgot_password_rate_limit(
            client_ip="10.0.1.99",
            normalized_email="victim@example.com",
            limiter=limiter,
            now=201.0,
        )

    # Window recovery after 600s
    check_forgot_password_rate_limit(
        client_ip="10.0.0.1",
        normalized_email="user0@example.com",
        limiter=limiter,
        now=705.0,
    )

    # Reset token probe limiter (limit = max(3 * 2, 10) = 10)
    for _ in range(10):
        check_reset_token_rate_limit(client_ip="10.0.2.1", limiter=limiter, now=300.0)
    with pytest.raises(RateLimitError):
        check_reset_token_rate_limit(client_ip="10.0.2.1", limiter=limiter, now=301.0)

    # Schema validation rules
    with pytest.raises(ValidationError):
        ForgotPasswordRequest(email="user@example.com", extra_field=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ResetPasswordRequest(
            token="x" * 24,
            new_password="Password One 1",
            confirm_password="Password Two 2",
        )
    with pytest.raises(ValidationError):
        ResetPasswordRequest(
            token="x" * 24,
            new_password="        ",
            confirm_password="        ",
        )
    valid_req = ResetPasswordRequest(
        token=f"  {'x' * 24}  ",
        new_password="  Valid Pass 123  ",
        confirm_password="  Valid Pass 123  ",
    )
    assert valid_req.token == "x" * 24
    assert valid_req.new_password == "  Valid Pass 123  "


def test_password_reset_all_roles_token_version_rollback_and_cleanup(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify full Stage 2 password reset lifecycle, token_version invalidation, rollback, and cleanup."""
    monkeypatch.setattr("app.core.security.get_settings", lambda: _make_settings())
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: _make_settings())
    monkeypatch.setattr("app.services.email_service.get_settings", lambda: _make_settings())

    company = Company(name="Reset Lifecycle Corp", is_active=True)
    inactive_company = Company(name="Inactive Reset Corp", is_active=False)
    db_session.add_all([company, inactive_company])
    db_session.flush()

    initial_pw = "InitialPass!123"
    users = {
        "customer": User(
            company_id=company.id,
            full_name="Customer User",
            email="cust.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.CUSTOMER.value,
            is_active=True,
            is_available_for_assignment=False,
        ),
        "agent": User(
            company_id=None,
            full_name="Agent User",
            email="agent.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.SUPPORT_AGENT.value,
            is_active=True,
            is_available_for_assignment=True,
        ),
        "lead": User(
            company_id=None,
            full_name="Lead User",
            email="lead.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.TEAM_LEAD.value,
            is_active=True,
            is_available_for_assignment=False,
        ),
        "admin": User(
            company_id=None,
            full_name="Admin User",
            email="admin.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.ADMIN.value,
            is_active=True,
            is_available_for_assignment=False,
        ),
        "inactive_user": User(
            company_id=None,
            full_name="Inactive User",
            email="inactive.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.SUPPORT_AGENT.value,
            is_active=False,
            is_available_for_assignment=False,
        ),
        "inactive_co_customer": User(
            company_id=inactive_company.id,
            full_name="Inactive Co Customer",
            email="inactco.reset@example.com",
            password_hash=hash_password(initial_pw),
            role=UserRole.CUSTOMER.value,
            is_active=True,
            is_available_for_assignment=False,
        ),
    }
    db_session.add_all(users.values())
    db_session.commit()

    sent_emails: list[dict[str, object]] = []

    def _capture_sender(*, to_email: str, reset_link: str, expire_minutes: int) -> None:
        sent_emails.append(
            {
                "to_email": to_email,
                "reset_link": reset_link,
                "expire_minutes": expire_minutes,
            }
        )

    base_now = datetime.now(UTC)

    # Unknown, inactive user, and inactive company customer return identical generic message and send 0 emails
    for email in (
        "unknown.nobody@example.com",
        "inactive.reset@example.com",
        "inactco.reset@example.com",
    ):
        res = auth_service.request_password_reset(
            db_session,
            ForgotPasswordRequest(email=email),
            now=base_now,
            email_sender=_capture_sender,
        )
        assert "If an active account exists" in res.message
    assert sent_emails == []

    # Email delivery failure rolls back without leaving any usable token
    def _failing_sender(**_kwargs: object) -> None:
        raise email_service.EmailDeliveryError("SMTP down")

    fail_res = auth_service.request_password_reset(
        db_session,
        ForgotPasswordRequest(email="cust.reset@example.com"),
        now=base_now,
        email_sender=_failing_sender,
    )
    assert "If an active account exists" in fail_res.message
    remaining_after_fail = db_session.scalars(
        select(PasswordResetToken).where(PasswordResetToken.user_id == users["customer"].id)
    ).all()
    assert remaining_after_fail == []

    # All 4 roles reset cleanly, invalidate old JWTs via token_version, and preserve profile/role/company
    for key, u in (
        ("customer", users["customer"]),
        ("agent", users["agent"]),
        ("lead", users["lead"]),
        ("admin", users["admin"]),
    ):
        original_role = u.role
        original_company = u.company_id
        original_active = u.is_active
        original_avail = u.is_available_for_assignment

        auth_before = auth_service.authenticate_user(
            db_session,
            LoginRequest(email=u.email, password=initial_pw),
        )
        old_token = auth_before.access_token
        assert auth_service.get_authenticated_user(db_session, old_token).id == u.id

        # Issue first token then supersede with second token -> first token becomes invalid
        auth_service.request_password_reset(
            db_session,
            ForgotPasswordRequest(email=u.email),
            now=base_now,
            email_sender=_capture_sender,
        )
        superseded_raw = _extract_token_from_link(str(sent_emails[-1]["reset_link"]))

        auth_service.request_password_reset(
            db_session,
            ForgotPasswordRequest(email=u.email.upper()),
            now=base_now + timedelta(seconds=5),
            email_sender=_capture_sender,
        )
        active_raw = _extract_token_from_link(str(sent_emails[-1]["reset_link"]))

        with pytest.raises(BadRequestError) as superseded_exc:
            auth_service.validate_password_reset_token(
                db_session,
                ResetTokenValidateRequest(token=superseded_raw),
                now=base_now + timedelta(minutes=1),
            )
        assert superseded_exc.value.code == "INVALID_OR_EXPIRED_RESET_TOKEN"

        # Validate succeeds without consuming token
        val_res = auth_service.validate_password_reset_token(
            db_session,
            ResetTokenValidateRequest(token=active_raw),
            now=base_now + timedelta(minutes=1),
        )
        assert val_res.valid is True

        # Expired timestamp check rejects without consuming
        with pytest.raises(BadRequestError) as exp_exc:
            auth_service.validate_password_reset_token(
                db_session,
                ResetTokenValidateRequest(token=active_raw),
                now=base_now + timedelta(minutes=31),
            )
        assert exp_exc.value.code == "INVALID_OR_EXPIRED_RESET_TOKEN"

        # Reset password succeeds atomically
        new_pw = f"NewSecurePass!_{key}_2026"
        reset_res = auth_service.reset_password_with_token(
            db_session,
            ResetPasswordRequest(token=active_raw, new_password=new_pw, confirm_password=new_pw),
            now=base_now + timedelta(minutes=2),
        )
        assert "password has been reset" in reset_res.message.lower()

        db_session.expire_all()
        reloaded = db_session.get(User, u.id)
        assert reloaded is not None
        assert reloaded.token_version == 2
        assert reloaded.role == original_role
        assert reloaded.company_id == original_company
        assert reloaded.is_active == original_active
        assert reloaded.is_available_for_assignment == original_avail

        # Old JWT is immediately rejected via token_version mismatch!
        with pytest.raises(UnauthorizedError) as stale_jwt_exc:
            auth_service.get_authenticated_user(db_session, old_token)
        assert stale_jwt_exc.value.code == "INVALID_TOKEN"

        # Reusing the same reset token fails
        with pytest.raises(BadRequestError) as reuse_exc:
            auth_service.reset_password_with_token(
                db_session,
                ResetPasswordRequest(token=active_raw, new_password="AnotherPass!123", confirm_password="AnotherPass!123"),
                now=base_now + timedelta(minutes=3),
            )
        assert reuse_exc.value.code == "INVALID_OR_EXPIRED_RESET_TOKEN"

        # Old password rejected, new password works and issues valid token_version=2 JWT
        with pytest.raises(UnauthorizedError):
            auth_service.authenticate_user(
                db_session,
                LoginRequest(email=u.email, password=initial_pw),
            )
        auth_after = auth_service.authenticate_user(
            db_session,
            LoginRequest(email=u.email, password=new_pw),
        )
        assert auth_service.get_authenticated_user(db_session, auth_after.access_token).id == u.id

    # Cleanup sweep removes expired/consumed tokens past retention while preserving recent ones
    cleaned = auth_service.cleanup_password_reset_tokens(
        db_session,
        now=base_now + timedelta(hours=26),
        retention_hours=24,
        batch_size=100,
    )
    assert cleaned >= 4


def test_concurrent_reset_token_single_use_and_scheduler_cleanup(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify PostgreSQL FOR UPDATE prevents concurrent double-consumption and scheduler cleans stale tokens."""
    SessionFactory = sessionmaker(
        bind=test_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: _make_settings())
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: _make_settings())
    monkeypatch.setattr("app.services.email_service.get_settings", lambda: _make_settings())

    setup_db = SessionFactory()
    created_user_id: int | None = None
    created_company_id: int | None = None
    raw_token = "CONCURRENT-RESET-TOKEN-0123456789ABCDEF"
    token_hash = hash_password_reset_token(raw_token)
    now = datetime.now(UTC)

    try:
        assert setup_db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
        co = Company(name="Concurrent Reset Co", is_active=True)
        setup_db.add(co)
        setup_db.flush()
        created_company_id = co.id

        user = User(
            company_id=co.id,
            full_name="Concurrent Reset User",
            email="concurrent.reset@example.com",
            password_hash=hash_password("OldConcurrent!1"),
            role=UserRole.CUSTOMER.value,
            is_active=True,
            is_available_for_assignment=False,
        )
        setup_db.add(user)
        setup_db.flush()
        created_user_id = user.id

        password_reset_repository.create(
            setup_db,
            user_id=user.id,
            token_hash=token_hash,
            expires_at=now + timedelta(minutes=30),
            created_at=now,
        )
        # Also seed an already-expired stale token to test scheduler cleanup
        password_reset_repository.create(
            setup_db,
            user_id=user.id,
            token_hash=hash_password_reset_token("EXPIRED-STALE-TOKEN-0123456789ABCDEF"),
            expires_at=now - timedelta(hours=48),
            created_at=now - timedelta(hours=49),
        )
        setup_db.commit()
    finally:
        setup_db.close()

    barrier = threading.Barrier(2)

    def _worker(new_pw: str) -> str:
        db = SessionFactory()
        try:
            assert db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
            barrier.wait(timeout=10)
            auth_service.reset_password_with_token(
                db,
                ResetPasswordRequest(token=raw_token, new_password=new_pw, confirm_password=new_pw),
                now=now + timedelta(minutes=1),
            )
            return "SUCCESS"
        except BadRequestError as exc:
            return exc.code
        finally:
            db.close()

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker, "WorkerOnePass!1")
            f2 = pool.submit(_worker, "WorkerTwoPass!2")
            outcomes = sorted([f1.result(timeout=15), f2.result(timeout=15)])

        assert outcomes == ["INVALID_OR_EXPIRED_RESET_TOKEN", "SUCCESS"]

        verify_db = SessionFactory()
        try:
            reloaded = verify_db.get(User, created_user_id)
            assert reloaded is not None
            assert reloaded.token_version == 2
        finally:
            verify_db.close()

        # Verify scheduler sweep cycle cleans up the expired stale token
        report = scheduler_service.run_sweep_cycle(
            session_factory=SessionFactory,
            now=now,
            batch_size=100,
        )
        assert report.reset_cleanup_error is None
        assert report.reset_tokens_cleaned >= 1
    finally:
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
            if created_company_id is not None:
                cleanup_db.execute(
                    text("DELETE FROM companies WHERE id = :cid"),
                    {"cid": created_company_id},
                )
            cleanup_db.commit()
        finally:
            cleanup_db.close()
