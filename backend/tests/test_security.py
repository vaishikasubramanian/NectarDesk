"""Unit tests for security configuration, Argon2id, invitation HMAC, and HS256 JWT."""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import jwt
from pydantic import BaseModel
import pytest

from app.core.config import Settings
from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
    build_error_payload,
    register_exception_handlers,
)
from app.core.security import (
    InvalidTokenError,
    JWT_ALGORITHM,
    create_access_token,
    decode_access_token,
    hash_invitation_code,
    hash_password,
    normalize_invitation_code,
    verify_invitation_code,
    verify_password,
)
from app.models.enums import UserRole

TEST_SECRET_KEY = "unit-test-jwt-secret-key-at-least-48-characters-long-001"
TEST_ALT_SECRET_KEY = "unit-test-jwt-secret-key-at-least-48-characters-long-002"
TEST_INVITATION_PEPPER = "unit-test-invitation-pepper-at-least-48-characters-001"
TEST_ALT_PEPPER = "unit-test-invitation-pepper-at-least-48-characters-002"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(
    *,
    secret_key: str | None = TEST_SECRET_KEY,
    invitation_pepper: str | None = TEST_INVITATION_PEPPER,
    access_token_expire_minutes: int = 60,
) -> Settings:
    """Construct isolated Settings without reading root .env."""
    return Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=secret_key,
        INVITATION_PEPPER=invitation_pepper,
        ACCESS_TOKEN_EXPIRE_MINUTES=access_token_expire_minutes,
    )


def test_password_hashing_and_verification() -> None:
    """Verify Argon2id hashing, verification, and malformed hash handling."""
    hashed = hash_password("StrongPassword!123")
    assert hashed.startswith("$argon2id$")
    assert hashed != "StrongPassword!123"
    assert verify_password("StrongPassword!123", hashed) is True
    assert verify_password("WrongPassword!123", hashed) is False
    assert verify_password("", hashed) is False
    assert verify_password("StrongPassword!123", "") is False
    assert verify_password("StrongPassword!123", "not-a-valid-argon2-hash") is False

    with pytest.raises(ValueError):
        hash_password("   ")


def test_security_configuration_validation() -> None:
    """Verify strict validation of SECRET_KEY, INVITATION_PEPPER, and token expiry."""
    valid = _make_settings()
    valid.validate_security_settings()
    assert valid.require_secret_key() == TEST_SECRET_KEY
    assert valid.require_invitation_pepper() == TEST_INVITATION_PEPPER

    # Missing, blank, placeholder, and short values must fail without leaking secrets
    for bad_secret in (
        None,
        "",
        "   ",
        "CHANGE_ME_GENERATE_RANDOM_SECRET_HEX_32",
        "change_me_lowercase_placeholder_over_32_chars",
        "too-short-secret",
    ):
        cfg_secret = _make_settings(secret_key=bad_secret)
        with pytest.raises(ValueError) as exc_info:
            cfg_secret.require_secret_key()
        if bad_secret and bad_secret.strip():
            assert bad_secret.strip() not in str(exc_info.value)

        cfg_pepper = _make_settings(invitation_pepper=bad_secret)
        with pytest.raises(ValueError) as pepper_exc:
            cfg_pepper.require_invitation_pepper()
        if bad_secret and bad_secret.strip():
            assert bad_secret.strip() not in str(pepper_exc.value)

    # Identical SECRET_KEY and INVITATION_PEPPER must be rejected
    identical = _make_settings(
        secret_key=TEST_SECRET_KEY,
        invitation_pepper=TEST_SECRET_KEY,
    )
    with pytest.raises(ValueError):
        identical.validate_security_settings()
    with pytest.raises(ValueError):
        identical.require_secret_key()
    with pytest.raises(ValueError):
        identical.require_invitation_pepper()

    # Non-positive expiration must fail
    for bad_minutes in (0, -15):
        bad_ttl = _make_settings(access_token_expire_minutes=bad_minutes)
        with pytest.raises(ValueError):
            bad_ttl.validate_security_settings()


def test_invitation_normalization_and_hmac_uses_only_pepper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify invitation normalization and confirm HMAC-SHA256 depends only on INVITATION_PEPPER."""
    assert normalize_invitation_code("  acme-demo-2026  ") == "ACME-DEMO-2026"
    with pytest.raises(ValueError):
        normalize_invitation_code("   ")

    monkeypatch.setattr(
        "app.core.security.get_settings",
        lambda: _make_settings(secret_key=TEST_SECRET_KEY, invitation_pepper=TEST_INVITATION_PEPPER),
    )
    digest_1 = hash_invitation_code("  acme-demo-2026 ")
    digest_2 = hash_invitation_code("ACME-DEMO-2026")
    assert digest_1 == digest_2
    assert len(digest_1) == 64
    assert "ACME-DEMO-2026" not in digest_1
    assert verify_invitation_code("acme-demo-2026", digest_1) is True
    assert verify_invitation_code("OTHER-CODE", digest_1) is False
    assert verify_invitation_code("   ", digest_1) is False

    # Changing SECRET_KEY must NOT alter the invitation hash
    monkeypatch.setattr(
        "app.core.security.get_settings",
        lambda: _make_settings(secret_key=TEST_ALT_SECRET_KEY, invitation_pepper=TEST_INVITATION_PEPPER),
    )
    digest_same_pepper = hash_invitation_code("ACME-DEMO-2026")
    assert digest_same_pepper == digest_1

    # Changing INVITATION_PEPPER MUST alter the invitation hash
    monkeypatch.setattr(
        "app.core.security.get_settings",
        lambda: _make_settings(secret_key=TEST_SECRET_KEY, invitation_pepper=TEST_ALT_PEPPER),
    )
    digest_different_pepper = hash_invitation_code("ACME-DEMO-2026")
    assert digest_different_pepper != digest_1
    assert verify_invitation_code("acme-demo-2026", digest_1) is False


def test_jwt_create_decode_expiration_and_tampering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HS256 claims, expiration, wrong-secret rejection, and tampering defense."""
    monkeypatch.setattr("app.core.security.get_settings", lambda: _make_settings())

    token = create_access_token(user_id=42, role=UserRole.CUSTOMER, company_id=7)
    decoded = decode_access_token(token)
    assert decoded.user_id == 42
    assert decoded.role == UserRole.CUSTOMER
    assert decoded.company_id == 7
    assert decoded.exp > decoded.iat

    # Expired token must raise InvalidTokenError
    expired_token = create_access_token(
        user_id=42,
        role=UserRole.SUPPORT_AGENT,
        company_id=None,
        expires_delta=timedelta(seconds=1),
    )
    raw_claims = jwt.decode(
        expired_token,
        TEST_SECRET_KEY,
        algorithms=[JWT_ALGORITHM],
    )
    raw_claims["exp"] = int((datetime.now(UTC) - timedelta(minutes=5)).timestamp())
    truly_expired = jwt.encode(raw_claims, TEST_SECRET_KEY, algorithm=JWT_ALGORITHM)
    with pytest.raises(InvalidTokenError):
        decode_access_token(truly_expired)

    # Token signed with wrong secret must be rejected without leaking SECRET_KEY
    forged = jwt.encode(
        {
            "sub": "42",
            "role": UserRole.ADMIN.value,
            "company_id": None,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=30)).timestamp()),
        },
        TEST_ALT_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError) as exc_info:
        decode_access_token(forged)
    assert TEST_SECRET_KEY not in str(exc_info.value)

    # Alg=none tampering must be rejected
    header_b64 = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    payload_b64 = token.split(".")[1]
    alg_none_token = f"{header_b64}.{payload_b64}."
    with pytest.raises(InvalidTokenError):
        decode_access_token(alg_none_token)

    # Payload role tampering without re-signing must be rejected
    parts = token.split(".")
    tampered_payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=="))
    tampered_payload["role"] = UserRole.ADMIN.value
    new_payload_b64 = (
        base64.urlsafe_b64encode(json.dumps(tampered_payload).encode()).rstrip(b"=").decode()
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(f"{parts[0]}.{new_payload_b64}.{parts[2]}")

    # Token signed with wrong HS384 algorithm must be rejected by HS256-only restriction
    hs384_token = jwt.encode(
        {
            "sub": "42",
            "role": UserRole.ADMIN.value,
            "company_id": None,
            "iat": int(datetime.now(UTC).timestamp()),
            "exp": int((datetime.now(UTC) + timedelta(minutes=30)).timestamp()),
        },
        TEST_SECRET_KEY,
        algorithm="HS384",
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(hs384_token)


def test_jwt_company_id_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify company_id only allows None or positive non-boolean ints on encode and decode."""
    monkeypatch.setattr("app.core.security.get_settings", lambda: _make_settings())

    # Valid None and positive integer
    token_none = create_access_token(user_id=10, role=UserRole.ADMIN, company_id=None)
    assert decode_access_token(token_none).company_id is None

    token_pos = create_access_token(user_id=11, role=UserRole.CUSTOMER, company_id=5)
    assert decode_access_token(token_pos).company_id == 5

    # Invalid values on token creation (including bool because bool subclasses int)
    for bad_company_id in (True, False, 0, -1, -99, "5", 1.5):
        with pytest.raises(ValueError):
            create_access_token(
                user_id=11,
                role=UserRole.CUSTOMER,
                company_id=bad_company_id,  # type: ignore[arg-type]
            )

    now_ts = int(datetime.now(UTC).timestamp())
    exp_ts = int((datetime.now(UTC) + timedelta(minutes=30)).timestamp())

    # Missing company_id claim must be rejected with InvalidTokenError
    missing_company_token = jwt.encode(
        {
            "sub": "11",
            "role": UserRole.CUSTOMER.value,
            "iat": now_ts,
            "exp": exp_ts,
        },
        TEST_SECRET_KEY,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(InvalidTokenError):
        decode_access_token(missing_company_token)

    # Invalid company_id claims in otherwise validly signed tokens must map to InvalidTokenError
    for bad_claim in (True, False, 0, -3, "5", 2.5):
        signed_bad = jwt.encode(
            {
                "sub": "11",
                "role": UserRole.CUSTOMER.value,
                "company_id": bad_claim,
                "iat": now_ts,
                "exp": exp_ts,
            },
            TEST_SECRET_KEY,
            algorithm=JWT_ALGORITHM,
        )
        with pytest.raises(InvalidTokenError):
            decode_access_token(signed_bad)


def test_exception_envelope_structure() -> None:
    """Verify domain exception defaults and ARCHITECTURE.md JSON error envelope."""
    payload = build_error_payload(code="CONFLICT", message="Duplicate email", details=None)
    assert payload == {
        "error": {
            "code": "CONFLICT",
            "message": "Duplicate email",
            "details": None,
        }
    }
    assert UnauthorizedError().status_code == 401
    assert ForbiddenError("Denied").status_code == 403
    assert ConflictError("Exists").status_code == 409
    assert BusinessRuleError("Invalid state").status_code == 422


def test_exception_handlers_responses() -> None:
    """Verify AppError, RequestValidationError (422), and unexpected exception (500) handlers."""

    class _SampleBody(BaseModel):
        count: int

    test_app = FastAPI()
    register_exception_handlers(test_app)

    @test_app.get("/raise-conflict")
    def _raise_conflict() -> None:
        raise ConflictError("Duplicate email", details={"field": "email"})

    @test_app.get("/raise-unauthorized")
    def _raise_unauthorized() -> None:
        raise UnauthorizedError("Authentication required.")

    @test_app.post("/validate")
    def _validate(body: _SampleBody) -> dict[str, int]:
        return {"count": body.count}

    @test_app.get("/boom")
    def _boom() -> None:
        raise RuntimeError("INTERNAL_SECRET_DETAIL_SHOULD_NOT_LEAK")

    client = TestClient(test_app, raise_server_exceptions=False)

    conflict_res = client.get("/raise-conflict")
    assert conflict_res.status_code == 409
    assert conflict_res.json() == {
        "error": {
            "code": "CONFLICT",
            "message": "Duplicate email",
            "details": {"field": "email"},
        }
    }

    unauth_res = client.get("/raise-unauthorized")
    assert unauth_res.status_code == 401
    assert unauth_res.headers.get("www-authenticate") == "Bearer"
    assert unauth_res.json()["error"]["code"] == "UNAUTHORIZED"

    validation_res = client.post("/validate", json={"count": "not-an-integer"})
    assert validation_res.status_code == 422
    val_body = validation_res.json()
    assert val_body["error"]["code"] == "VALIDATION_ERROR"
    assert val_body["error"]["message"] == "Request validation failed."
    assert isinstance(val_body["error"]["details"], list)
    assert len(val_body["error"]["details"]) == 1

    boom_res = client.get("/boom")
    assert boom_res.status_code == 500
    assert boom_res.json() == {
        "error": {
            "code": "INTERNAL_ERROR",
            "message": "An unexpected internal server error occurred.",
            "details": None,
        }
    }
    assert "INTERNAL_SECRET_DETAIL_SHOULD_NOT_LEAK" not in boom_res.text
