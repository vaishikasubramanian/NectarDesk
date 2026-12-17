"""Authentication API endpoints: Customer registration, login, and profile lookup."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.core.rate_limit import (
    require_forgot_password_rate_limit,
    require_reset_token_rate_limit,
)
from app.models.user import User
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
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new Customer account using a company invitation code",
)
def register_customer(
    payload: RegisterCustomerRequest,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    """Create a Customer user via a validated invitation code and return an access token."""
    return auth_service.register_customer(db, payload)


@router.post(
    "/login",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate credentials and issue a Bearer JWT access token",
)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> AuthTokenResponse:
    """Authenticate an active user and issue an HS256 Bearer access token."""
    return auth_service.authenticate_user(db, payload)


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Return the currently authenticated user's profile",
)
def get_me(
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    """Return the authenticated user's profile from the live database record."""
    return UserResponse.model_validate(current_user)


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_200_OK,
    summary="Request a single-use password reset link without revealing account existence",
)
def forgot_password(
    payload: ForgotPasswordRequest = Depends(require_forgot_password_rate_limit),
    db: Session = Depends(get_db),
) -> ForgotPasswordResponse:
    """Issue a hashed password reset token and email its link for eligible active accounts."""
    return auth_service.request_password_reset(db, payload)


@router.post(
    "/reset-password/validate",
    response_model=ResetTokenValidateResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_reset_token_rate_limit)],
    summary="Validate an unused, unexpired password reset token",
)
def validate_reset_password_token(
    payload: ResetTokenValidateRequest,
    db: Session = Depends(get_db),
) -> ResetTokenValidateResponse:
    """Check whether a submitted password reset token is valid without consuming it."""
    return auth_service.validate_password_reset_token(db, payload)


@router.post(
    "/reset-password",
    response_model=ResetPasswordResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_reset_token_rate_limit)],
    summary="Reset a user's password using a valid single-use reset token",
)
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> ResetPasswordResponse:
    """Validate and consume a reset token, update password_hash, and increment token_version."""
    return auth_service.reset_password_with_token(db, payload)
