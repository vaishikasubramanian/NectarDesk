"""Pydantic v2 schemas for Admin user, role, and Support Agent availability management."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import UserRole
from app.schemas.auth import NormalizedEmail, TrimmedStr, UserResponse

_INTERNAL_STAFF_ROLES = frozenset(
    {UserRole.SUPPORT_AGENT, UserRole.TEAM_LEAD, UserRole.ADMIN}
)


class UserCreateRequest(BaseModel):
    """Admin-only payload to create an internal staff account (never Customer)."""

    model_config = ConfigDict(extra="forbid")

    full_name: TrimmedStr = Field(..., min_length=2, max_length=150)
    email: NormalizedEmail
    password: str = Field(..., min_length=8, max_length=128)
    role: UserRole
    is_active: bool = True
    is_available_for_assignment: bool | None = None

    @field_validator("password")
    @classmethod
    def reject_whitespace_only_password(cls, value: str) -> str:
        """Reject whitespace-only passwords while preserving intentional spaces."""
        if not value.strip():
            raise ValueError("Password must not consist solely of whitespace.")
        return value

    @field_validator("role")
    @classmethod
    def require_internal_staff_role(cls, value: UserRole) -> UserRole:
        """Restrict Admin user creation to internal staff roles only."""
        if value not in _INTERNAL_STAFF_ROLES:
            raise ValueError(
                "Admin user creation supports only Support Agent, Team Lead, or Admin roles; "
                "Customer registration requires an invitation code."
            )
        return value

    @model_validator(mode="after")
    def validate_availability_for_role(self) -> UserCreateRequest:
        """Allow round-robin availability opt-in only for Support Agent accounts."""
        if (
            self.is_available_for_assignment is True
            and self.role != UserRole.SUPPORT_AGENT
        ):
            raise ValueError(
                "is_available_for_assignment can be enabled only for Support Agent users."
            )
        return self


class UserUpdateRequest(BaseModel):
    """Admin-only partial update payload for user profile, internal role, or status."""

    model_config = ConfigDict(extra="forbid")

    full_name: TrimmedStr | None = Field(default=None, min_length=2, max_length=150)
    role: UserRole | None = None
    is_active: bool | None = None
    is_available_for_assignment: bool | None = None

    @model_validator(mode="after")
    def validate_non_empty_and_non_null(self) -> UserUpdateRequest:
        """Require at least one field and reject null values for non-nullable fields."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided to update a user.")
        for non_null_field in (
            "full_name",
            "role",
            "is_active",
            "is_available_for_assignment",
        ):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null.")
        return self


class AgentAvailabilityUpdateRequest(BaseModel):
    """Admin-only payload to toggle Support Agent round-robin assignment availability."""

    model_config = ConfigDict(extra="forbid")

    is_available_for_assignment: bool


__all__ = [
    "AgentAvailabilityUpdateRequest",
    "UserCreateRequest",
    "UserResponse",
    "UserUpdateRequest",
]
