"""Business services for secure CompanyInvitation generation, listing, and revocation."""

from __future__ import annotations

import secrets

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.security import hash_invitation_code
from app.models.enums import UserRole
from app.models.user import User
from app.repositories import company_repository, invitation_repository
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.invitation import (
    InvitationCreatedResponse,
    InvitationCreateRequest,
    InvitationResponse,
)

# Unambiguous uppercase alphanumeric characters (omitting 0/O and 1/I)
_INVITATION_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _extract_constraint_name(exc: IntegrityError) -> str | None:
    """Extract the PostgreSQL constraint/index name from a SQLAlchemy IntegrityError."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return None


def _require_active_admin(acting_admin: User) -> None:
    """Enforce Admin authorization inside the service layer as defense-in-depth."""
    if acting_admin.role != UserRole.ADMIN.value or not acting_admin.is_active:
        raise ForbiddenError(
            "Only active Administrators can manage company invitations.",
            code="INSUFFICIENT_PERMISSIONS",
        )


def _generate_invitation_code() -> str:
    """Generate a high-entropy random invitation code using Python's CSPRNG."""
    groups = [
        "".join(secrets.choice(_INVITATION_ALPHABET) for _ in range(4))
        for _ in range(3)
    ]
    return f"ND-{'-'.join(groups)}"


def create_invitation(
    db: Session,
    *,
    payload: InvitationCreateRequest,
    acting_admin: User,
) -> InvitationCreatedResponse:
    """Generate a hashed company invitation and reveal plaintext code once in the response."""
    _require_active_admin(acting_admin)

    company = company_repository.get_by_id_for_update(db, payload.company_id)
    if company is None:
        db.rollback()
        raise NotFoundError("Company not found.")
    if not company.is_active:
        db.rollback()
        raise BusinessRuleError(
            "Cannot create an invitation for an inactive company.",
            code="INACTIVE_COMPANY",
        )

    plain_code = _generate_invitation_code()
    code_hash = hash_invitation_code(plain_code)

    try:
        invitation = invitation_repository.create(
            db,
            company_id=company.id,
            code_hash=code_hash,
            label=payload.label,
            created_by_user_id=acting_admin.id,
            max_uses=payload.max_uses,
            expires_at=payload.expires_at,
            is_active=True,
        )
        db.commit()
        db.refresh(invitation)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_company_invitations_code_hash":
            raise ConflictError("Invitation code collision; please retry.") from exc
        raise
    except Exception:
        db.rollback()
        raise

    base = InvitationResponse.model_validate(invitation)
    return InvitationCreatedResponse(
        **base.model_dump(exclude={"is_expired", "is_exhausted"}),
        invitation_code=plain_code,
    )


def list_invitations(
    db: Session,
    *,
    acting_admin: User,
    company_id: int | None = None,
    is_active: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[InvitationResponse]:
    """List paginated non-secret invitation metadata for Admins."""
    _require_active_admin(acting_admin)
    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = invitation_repository.list_filtered(
        db,
        company_id=company_id,
        is_active=is_active,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[InvitationResponse](
        items=[InvitationResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def revoke_invitation(
    db: Session,
    *,
    invitation_id: int,
    acting_admin: User,
) -> InvitationResponse:
    """Revoke an invitation by setting is_active=False inside a row-locked transaction."""
    _require_active_admin(acting_admin)

    invitation = invitation_repository.get_by_id_for_update(db, invitation_id)
    if invitation is None:
        db.rollback()
        raise NotFoundError("Invitation not found.")

    try:
        invitation.is_active = False
        db.commit()
        db.refresh(invitation)
    except Exception:
        db.rollback()
        raise

    return InvitationResponse.model_validate(invitation)
