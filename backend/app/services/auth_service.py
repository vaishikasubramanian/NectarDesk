"""Authentication, Customer invitation registration, and DB-backed token resolution."""

from __future__ import annotations

from datetime import UTC, datetime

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
    hash_invitation_code,
    hash_password,
    normalize_invitation_code,
    password_needs_rehash,
    verify_password,
)
from app.models.enums import UserRole
from app.models.user import User
from app.repositories import contact_repository, invitation_repository, user_repository
from app.schemas.auth import (
    AuthTokenResponse,
    LoginRequest,
    RegisterCustomerRequest,
    UserResponse,
)

# Fixed valid Argon2id dummy hash used to equalize login timing for unknown emails.
_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$lOl4ejI4FHR/r6jic2uReg"
    "$71nWL6bPTp90wZIcgx01KWKRFtTFWBe7iGa4JI/PBoU"
)

_INVALID_INVITATION_MESSAGE = "Invalid or expired invitation code."
_INVALID_CREDENTIALS_MESSAGE = "Invalid email or password."
_INVALID_TOKEN_MESSAGE = "Invalid or expired authentication token."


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
