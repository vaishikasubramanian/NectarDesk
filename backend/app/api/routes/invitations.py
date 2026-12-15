"""Admin-only company invitation generation, listing, and revocation endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.invitation import (
    InvitationCreatedResponse,
    InvitationCreateRequest,
    InvitationResponse,
)
from app.services import invitation_service

router = APIRouter(prefix="/invitations", tags=["Invitations"])


@router.post(
    "",
    response_model=InvitationCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Generate a hashed company invitation code (plaintext returned once)",
)
def create_invitation(
    payload: InvitationCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InvitationCreatedResponse:
    """Create a secure company invitation revealing the plaintext code only once (Admin only)."""
    return invitation_service.create_invitation(
        db,
        payload=payload,
        acting_admin=current_admin,
    )


@router.get(
    "",
    response_model=PaginatedResponse[InvitationResponse],
    status_code=status.HTTP_200_OK,
    summary="List company invitations without exposing hashes or plaintext codes",
)
def list_invitations(
    company_id: int | None = Query(default=None, ge=1),
    is_active: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaginatedResponse[InvitationResponse]:
    """Return paginated invitation metadata (Admin only)."""
    return invitation_service.list_invitations(
        db,
        acting_admin=current_admin,
        company_id=company_id,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/{invitation_id}/revoke",
    response_model=InvitationResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke an active company invitation",
)
def revoke_invitation(
    invitation_id: int = Path(..., ge=1),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> InvitationResponse:
    """Revoke an invitation so it can no longer be used for registration (Admin only)."""
    return invitation_service.revoke_invitation(
        db,
        invitation_id=invitation_id,
        acting_admin=current_admin,
    )
