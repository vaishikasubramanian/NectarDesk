"""Cryptographic security primitives: Argon2id passwords, invitation HMAC, and HS256 JWT."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import hashlib
import hmac

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt import InvalidTokenError as PyJWTError

from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError
from app.models.enums import UserRole

JWT_ALGORITHM = "HS256"

# Argon2id password hasher (balanced secure defaults provided by argon2-cffi)
_password_hasher = PasswordHasher(type=Type.ID)


class InvalidTokenError(UnauthorizedError):
    """Raised when a bearer JWT is invalid, malformed, expired, or uses wrong algorithm."""

    def __init__(self, message: str = "Invalid or expired authentication token.") -> None:
        super().__init__(message, code="INVALID_TOKEN")


@dataclass(frozen=True)
class TokenPayload:
    """Validated claims decoded from an NectarDesk access JWT."""

    user_id: int
    role: UserRole
    company_id: int | None
    iat: int
    exp: int


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if not isinstance(plain_password, str) or not plain_password.strip():
        raise ValueError("Password must not be empty.")
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash without raising."""
    if not plain_password or not password_hash:
        return False
    try:
        return bool(_password_hasher.verify(password_hash, plain_password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Check whether an existing password hash should be re-hashed on next login."""
    if not password_hash:
        return False
    try:
        return bool(_password_hasher.check_needs_rehash(password_hash))
    except InvalidHashError:
        return False


def normalize_invitation_code(code: str) -> str:
    """Normalize an invitation code consistently before HMAC-SHA256 hashing."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("Invitation code must not be empty.")
    return code.strip().upper()


def hash_invitation_code(code: str) -> str:
    """Compute HMAC-SHA256 digest of a normalized invitation code using INVITATION_PEPPER only."""
    pepper = get_settings().require_invitation_pepper()
    normalized_code = normalize_invitation_code(code)
    return hmac.new(
        pepper.encode("utf-8"),
        normalized_code.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_invitation_code(code: str, expected_code_hash: str) -> bool:
    """Verify an invitation code against a stored HMAC-SHA256 digest in constant time."""
    if not expected_code_hash:
        return False
    try:
        computed = hash_invitation_code(code)
    except ValueError:
        return False
    return hmac.compare_digest(computed, expected_code_hash)


def _validate_company_id(value: object) -> int | None:
    """Validate that company_id is None or a positive non-boolean integer."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("company_id must be a positive integer or None.")
    return value


def create_access_token(
    *,
    user_id: int,
    role: UserRole | str,
    company_id: int | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed HS256 JWT access token for an authenticated user."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("user_id must be a positive integer.")

    validated_company_id = _validate_company_id(company_id)
    validated_role = UserRole(role)
    settings = get_settings()
    secret_key = settings.require_secret_key()

    if expires_delta is not None:
        if expires_delta.total_seconds() <= 0:
            raise ValueError("expires_delta must be positive.")
        ttl = expires_delta
    else:
        if settings.ACCESS_TOKEN_EXPIRE_MINUTES <= 0:
            raise ValueError("ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer.")
        ttl = timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)

    now = datetime.now(UTC)
    expire_at = now + ttl
    claims = {
        "sub": str(user_id),
        "role": validated_role.value,
        "company_id": validated_company_id,
        "iat": int(now.timestamp()),
        "exp": int(expire_at.timestamp()),
    }
    return jwt.encode(claims, secret_key, algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> TokenPayload:
    """Decode and validate an HS256 JWT without exposing secret material on failure."""
    if not isinstance(token, str) or not token.strip():
        raise InvalidTokenError()

    secret_key = get_settings().require_secret_key()

    try:
        payload = jwt.decode(
            token,
            secret_key,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "role", "iat", "exp"]},
        )
    except PyJWTError as exc:
        raise InvalidTokenError() from exc

    if "company_id" not in payload:
        raise InvalidTokenError()

    raw_sub = payload.get("sub")
    raw_role = payload.get("role")
    raw_company_id = payload.get("company_id")
    raw_iat = payload.get("iat")
    raw_exp = payload.get("exp")

    try:
        user_id = int(str(raw_sub))
        if user_id <= 0:
            raise ValueError("sub must be positive")
        role = UserRole(str(raw_role))
        company_id = _validate_company_id(raw_company_id)
        iat = int(raw_iat)
        exp = int(raw_exp)
    except (TypeError, ValueError) as exc:
        raise InvalidTokenError() from exc

    return TokenPayload(
        user_id=user_id,
        role=role,
        company_id=company_id,
        iat=iat,
        exp=exp,
    )
