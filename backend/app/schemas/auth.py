"""Pydantic v2 schemas for Customer registration, login, and authenticated user responses."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
)

from app.models.enums import UserRole


def _strip_string(value: Any) -> Any:
    """Trim surrounding whitespace from string inputs before length checks."""
    if isinstance(value, str):
        return value.strip()
    return value


def _normalize_email(value: Any) -> Any:
    """Trim surrounding whitespace and lowercase email addresses consistently."""
    if isinstance(value, str):
        return value.strip().lower()
    return value


TrimmedStr = Annotated[str, BeforeValidator(_strip_string)]
NormalizedEmail = Annotated[EmailStr, BeforeValidator(_normalize_email)]


class RegisterCustomerRequest(BaseModel):
    """Public Customer sign-up payload requiring a valid company invitation code."""

    model_config = ConfigDict(extra="forbid")

    full_name: TrimmedStr = Field(..., min_length=2, max_length=150)
    email: NormalizedEmail
    password: str = Field(..., min_length=8, max_length=128)
    invitation_code: TrimmedStr = Field(..., min_length=1, max_length=128)

    @field_validator("password")
    @classmethod
    def reject_whitespace_only_password(cls, value: str) -> str:
        """Reject whitespace-only passwords while preserving intentional spaces."""
        if not value.strip():
            raise ValueError("Password must not consist solely of whitespace.")
        return value


class LoginRequest(BaseModel):
    """Email/password authentication payload across all four NectarDesk roles."""

    model_config = ConfigDict(extra="forbid")

    email: NormalizedEmail
    password: str = Field(..., min_length=1, max_length=128)


class UserResponse(BaseModel):
    """Publicly safe representation of an authenticated user (never includes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    email: EmailStr
    role: UserRole
    company_id: int | None
    is_active: bool
    is_available_for_assignment: bool
    created_at: datetime


class AuthTokenResponse(BaseModel):
    """Access token envelope returned upon successful Customer registration or login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(..., gt=0)
    user: UserResponse
