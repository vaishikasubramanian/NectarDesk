"""Admin-only user management, role update, and Support Agent availability endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.auth import UserResponse
from app.schemas.common import PaginatedResponse
from app.schemas.user import (
    AgentAvailabilityUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.services import user_service

router = APIRouter(prefix="/users", tags=["Users"])


@router.get(
    "",
    response_model=PaginatedResponse[UserResponse],
    status_code=status.HTTP_200_OK,
    summary="List users with optional role, status, availability, and search filters",
)
def list_users(
    role: UserRole | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    is_available_for_assignment: bool | None = Query(default=None),
    company_id: int | None = Query(default=None, ge=1),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaginatedResponse[UserResponse]:
    """Return paginated users from the Admin user directory."""
    return user_service.list_users(
        db,
        acting_admin=current_admin,
        role=role,
        is_active=is_active,
        is_available_for_assignment=is_available_for_assignment,
        company_id=company_id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an internal staff account (Support Agent, Team Lead, or Admin)",
)
def create_staff_user(
    payload: UserCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Create a new internal staff account with company_id=None (Admin only)."""
    return user_service.create_staff_user(
        db,
        payload,
        acting_admin=current_admin,
    )


@router.get(
    "/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a user profile by ID",
)
def get_user(
    user_id: int = Path(..., ge=1),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Return a single user record (Admin only)."""
    return user_service.get_user(db, user_id, acting_admin=current_admin)


@router.patch(
    "/{user_id}",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a user's profile, role, active state, or availability",
)
def update_user(
    payload: UserUpdateRequest,
    user_id: int = Path(..., ge=1),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Update a user atomically with self-protection and last-Admin guards (Admin only)."""
    return user_service.update_user(
        db,
        target_user_id=user_id,
        payload=payload,
        acting_admin=current_admin,
    )


@router.patch(
    "/{user_id}/availability",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Update round-robin assignment availability for a Support Agent",
)
def update_agent_availability(
    payload: AgentAvailabilityUpdateRequest,
    user_id: int = Path(..., ge=1),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> UserResponse:
    """Toggle Support Agent assignment availability (Admin only)."""
    return user_service.update_agent_availability(
        db,
        target_user_id=user_id,
        payload=payload,
        acting_admin=current_admin,
    )
