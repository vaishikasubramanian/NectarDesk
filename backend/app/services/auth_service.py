"""Authentication, Customer invitation registration, and DB-backed token resolution."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    AppError,
    BadRequestError,
    ConflictError,
    ForbiddenError,
    UnauthorizedError,
)
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_password_reset_token,
    hash_invitation_code,
    hash_password,
    hash_password_reset_token,
    normalize_invitation_code,
    password_needs_rehash,
    verify_password,
)
from app.models.enums import UserRole
from app.models.user import User
from app.repositories import (
    contact_repository,
    invitation_repository,
    password_reset_repository,
    user_repository,
)
from app.schemas.auth import (
    AuthTokenResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    RegisterCustomerRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    ResetTokenValidateRequest,
    ResetTokenValidateResponse,
    UserResponse,
)
from app.services import email_service

logger = logging.getLogger(__name__)

# Fixed valid Argon2id dummy hash used to equalize login timing for unknown emails.
_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$lOl4ejI4FHR/r6jic2uReg"
    "$71nWL6bPTp90wZIcgx01KWKRFtTFWBe7iGa4JI/PBoU"
)

_INVALID_INVITATION_MESSAGE = "Invalid or expired invitation code."
_INVALID_CREDENTIALS_MESSAGE = "Invalid email or password."
_INVALID_TOKEN_MESSAGE = "Invalid or expired authentication token."
_GENERIC_FORGOT_PASSWORD_MESSAGE = (
    "If an active account exists for that email, a password reset link has been sent."
)
_INVALID_RESET_TOKEN_MESSAGE = "This password reset link is invalid or has expired."


def _extract_constraint_name(exc: IntegrityError) -> str | None:
    """Return the PostgreSQL constraint or index name from a SQLAlchemy IntegrityError."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return None


def _map_registration_integrity_error(exc: IntegrityError) -> AppError | None:
    """Map recognized registration DB constraint violations to domain errors."""
    constraint_name = _extract_constraint_name(exc)
    if constraint_name in {
        "uq_users_email_lower",
        "uq_contacts_company_email_lower",
        "uq_contacts_user_id",
    }:
        return ConflictError("An account with this email already exists.")
    if constraint_name == "chk_invitation_usage":
        return BadRequestError(
            _INVALID_INVITATION_MESSAGE,
            code="INVALID_INVITATION",
        )
    return None


def register_customer(
    db: Session,
    payload: RegisterCustomerRequest,
) -> AuthTokenResponse:
    """Register a Customer account atomically using a locked company invitation."""
    normalized_email = payload.email.strip().lower()

    try:
        normalize_invitation_code(payload.invitation_code)
    except ValueError as exc:
        raise BadRequestError(
            _INVALID_INVITATION_MESSAGE,
            code="INVALID_INVITATION",
        ) from exc

    code_hash = hash_invitation_code(payload.invitation_code)
    invitation = invitation_repository.get_by_code_hash_for_update(db, code_hash)

    now = datetime.now(UTC)
    if (
        invitation is None
        or not invitation.is_active
        or (invitation.expires_at is not None and invitation.expires_at <= now)
        or (invitation.max_uses is not None and invitation.used_count >= invitation.max_uses)
        or invitation.company is None
        or not invitation.company.is_active
    ):
        db.rollback()
        raise BadRequestError(
            _INVALID_INVITATION_MESSAGE,
            code="INVALID_INVITATION",
        )

    company = invitation.company

    if user_repository.get_by_email_ci(db, normalized_email) is not None:
        db.rollback()
        raise ConflictError("An account with this email already exists.")

    existing_contact = contact_repository.get_by_company_and_email_ci(
        db,
        company.id,
        normalized_email,
    )
    if existing_contact is not None:
        if existing_contact.user_id is not None:
            db.rollback()
            raise ConflictError("An account with this email already exists.")
        if not existing_contact.is_active:
            db.rollback()
            raise ForbiddenError(
                "This contact account is inactive. Please contact support.",
                code="INACTIVE_CONTACT",
            )

    try:
        invitation.used_count += 1
        user = user_repository.create(
            db,
            company_id=company.id,
            full_name=payload.full_name,
            email=normalized_email,
            password_hash=hash_password(payload.password),
            role=UserRole.CUSTOMER,
            is_active=True,
            is_available_for_assignment=False,
        )

        if existing_contact is not None:
            # Link only user_id; preserve existing CRM full_name, phone, and job_title
            existing_contact.user_id = user.id
        else:
            contact_repository.create(
                db,
                company_id=company.id,
                user_id=user.id,
                full_name=payload.full_name,
                email=normalized_email,
            )

        db.flush()

        settings = get_settings()
        access_token = create_access_token(
            user_id=user.id,
            role=user.role,
            company_id=user.company_id,
            token_version=user.token_version,
        )
        decode_access_token(access_token)
        user_response = UserResponse.model_validate(user)
        expires_in = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        mapped = _map_registration_integrity_error(exc)
        if mapped is not None:
            raise mapped from exc
        raise
    except Exception:
        db.rollback()
        raise

    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=user_response,
    )


def authenticate_user(db: Session, payload: LoginRequest) -> AuthTokenResponse:
    """Authenticate an active user and return a signed JWT access token."""
    normalized_email = payload.email.strip().lower()
    user = user_repository.get_by_email_ci(db, normalized_email)

    if user is None:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        raise UnauthorizedError(_INVALID_CREDENTIALS_MESSAGE)

    if not verify_password(payload.password, user.password_hash):
        raise UnauthorizedError(_INVALID_CREDENTIALS_MESSAGE)

    if not user.is_active:
        raise UnauthorizedError(_INVALID_CREDENTIALS_MESSAGE)

    if user.role == UserRole.CUSTOMER and (
        user.company is None or not user.company.is_active
    ):
        raise ForbiddenError(
            "Your company account is inactive. Please contact support.",
            code="INACTIVE_COMPANY",
        )

    if password_needs_rehash(user.password_hash):
        try:
            user.password_hash = hash_password(payload.password)
            db.commit()
        except Exception:
            db.rollback()
            raise

    settings = get_settings()
    access_token = create_access_token(
        user_id=user.id,
        role=user.role,
        company_id=user.company_id,
        token_version=user.token_version,
    )
    return AuthTokenResponse(
        access_token=access_token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserResponse.model_validate(user),
    )


def get_authenticated_user(db: Session, token: str) -> User:
    """Decode JWT and verify user existence, active state, company status, and DB claims."""
    token_payload = decode_access_token(token)
    user = user_repository.get_by_id_with_company(db, token_payload.user_id)

    if user is None or not user.is_active:
        raise UnauthorizedError(_INVALID_TOKEN_MESSAGE, code="INVALID_TOKEN")

    if (
        user.role != token_payload.role.value
        or user.company_id != token_payload.company_id
        or user.token_version != token_payload.token_version
    ):
        raise UnauthorizedError(_INVALID_TOKEN_MESSAGE, code="INVALID_TOKEN")

    if user.role == UserRole.CUSTOMER and (
        user.company is None or not user.company.is_active
    ):
        raise ForbiddenError(
            "Your company account is inactive. Please contact support.",
            code="INACTIVE_COMPANY",
        )

    return user


def _is_user_eligible_for_password_reset(user: User | None) -> bool:
    """Return whether user is active and (if Customer) linked to an active company."""
    if user is None or not user.is_active:
        return False
    if user.role == UserRole.CUSTOMER.value:
        return user.company is not None and bool(user.company.is_active)
    return True


def request_password_reset(
    db: Session,
    payload: ForgotPasswordRequest,
    *,
    now: datetime | None = None,
    email_sender: Callable[..., None] | None = None,
) -> ForgotPasswordResponse:
    """Issue a hashed single-use reset token and deliver email atomically without enumeration."""
    normalized_email = payload.email.strip().lower()
    effective_now = now or datetime.now(UTC)
    settings = get_settings()

    user = user_repository.get_by_email_ci(db, normalized_email)
    if not _is_user_eligible_for_password_reset(user):
        # Equalize work subtly without exposing user existence or status
        hash_password_reset_token("dummy-timing-equalizer-token")
        return ForgotPasswordResponse(message=_GENERIC_FORGOT_PASSWORD_MESSAGE)

    assert user is not None
    raw_token = generate_password_reset_token()
    token_hash = hash_password_reset_token(raw_token)
    expires_at = effective_now + timedelta(
        minutes=settings.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
    )
    reset_link = email_service.build_password_reset_link(raw_token)
    sender = email_sender or email_service.send_password_reset_email

    try:
        password_reset_repository.invalidate_open_tokens_for_user(
            db,
            user.id,
            used_at=effective_now,
        )
        password_reset_repository.create(
            db,
            user_id=user.id,
            token_hash=token_hash,
            expires_at=expires_at,
            created_at=effective_now,
        )
        # Deliver before committing so failed email delivery never leaves a usable token
        sender(
            to_email=user.email,
            reset_link=reset_link,
            expire_minutes=settings.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("Password reset request failed safely (%s)", type(exc).__name__)

    return ForgotPasswordResponse(message=_GENERIC_FORGOT_PASSWORD_MESSAGE)


def validate_password_reset_token(
    db: Session,
    payload: ResetTokenValidateRequest,
    *,
    now: datetime | None = None,
) -> ResetTokenValidateResponse:
    """Validate an unused, unexpired reset token without consuming it."""
    effective_now = now or datetime.now(UTC)
    try:
        token_hash = hash_password_reset_token(payload.token)
    except ValueError as exc:
        raise BadRequestError(
            _INVALID_RESET_TOKEN_MESSAGE,
            code="INVALID_OR_EXPIRED_RESET_TOKEN",
        ) from exc

    token_row = password_reset_repository.get_by_token_hash_for_update(db, token_hash)
    if (
        token_row is None
        or token_row.used_at is not None
        or token_row.expires_at <= effective_now
    ):
        db.rollback()
        raise BadRequestError(
            _INVALID_RESET_TOKEN_MESSAGE,
            code="INVALID_OR_EXPIRED_RESET_TOKEN",
        )

    user = user_repository.get_by_id_with_company(db, token_row.user_id)
    if not _is_user_eligible_for_password_reset(user):
        db.rollback()
        raise BadRequestError(
            _INVALID_RESET_TOKEN_MESSAGE,
            code="INVALID_OR_EXPIRED_RESET_TOKEN",
        )

    expires_at = token_row.expires_at
    db.rollback()
    return ResetTokenValidateResponse(expires_at=expires_at)


def reset_password_with_token(
    db: Session,
    payload: ResetPasswordRequest,
    *,
    now: datetime | None = None,
) -> ResetPasswordResponse:
    """Consume a single-use token, update password_hash, and increment token_version."""
    effective_now = now or datetime.now(UTC)
    try:
        token_hash = hash_password_reset_token(payload.token)
    except ValueError as exc:
        raise BadRequestError(
            _INVALID_RESET_TOKEN_MESSAGE,
            code="INVALID_OR_EXPIRED_RESET_TOKEN",
        ) from exc

    try:
        token_row = password_reset_repository.get_by_token_hash_for_update(db, token_hash)
        if (
            token_row is None
            or token_row.used_at is not None
            or token_row.expires_at <= effective_now
        ):
            db.rollback()
            raise BadRequestError(
                _INVALID_RESET_TOKEN_MESSAGE,
                code="INVALID_OR_EXPIRED_RESET_TOKEN",
            )

        locked_user = user_repository.get_by_id_for_update(db, token_row.user_id)
        if not _is_user_eligible_for_password_reset(locked_user):
            db.rollback()
            raise BadRequestError(
                _INVALID_RESET_TOKEN_MESSAGE,
                code="INVALID_OR_EXPIRED_RESET_TOKEN",
            )
        assert locked_user is not None

        # Update only password_hash and token_version; preserve role, company, and status
        locked_user.password_hash = hash_password(payload.new_password)
        locked_user.token_version = locked_user.token_version + 1
        token_row.used_at = effective_now
        password_reset_repository.invalidate_open_tokens_for_user(
            db,
            locked_user.id,
            used_at=effective_now,
            exclude_token_id=token_row.id,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return ResetPasswordResponse(
        message="Your password has been reset. You may now sign in with your new password."
    )


def cleanup_password_reset_tokens(
    db: Session,
    *,
    now: datetime | None = None,
    retention_hours: int = 24,
    batch_size: int = 500,
) -> int:
    """Delete expired or consumed password reset tokens older than the retention window."""
    if retention_hours < 0:
        raise ValueError("retention_hours must be non-negative.")
    effective_now = now or datetime.now(UTC)
    cutoff = effective_now - timedelta(hours=retention_hours)
    try:
        deleted = password_reset_repository.delete_expired_or_used_before(
            db,
            cutoff=cutoff,
            batch_size=batch_size,
        )
        db.commit()
        return deleted
    except Exception:
        db.rollback()
        raise
