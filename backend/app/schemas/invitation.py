"""Pydantic v2 schemas for Admin company invitation creation, listing, and revocation."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.schemas.common import OptionalTrimmedStr


class InvitationCreateRequest(BaseModel):
    """Admin-only payload for generating a hashed company invitation code."""

    model_config = ConfigDict(extra="forbid")

    company_id: int = Field(..., gt=0)
    label: OptionalTrimmedStr = Field(default=None, max_length=100)
    max_uses: int | None = Field(default=None, ge=1)
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def validate_future_timezone_aware_expiry(
        cls,
        value: datetime | None,
    ) -> datetime | None:
        """Require optional expires_at to be timezone-aware and strictly in the future."""
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("expires_at must include a timezone offset (UTC recommended).")
        normalized = value.astimezone(UTC)
        if normalized <= datetime.now(UTC):
            raise ValueError("expires_at must be in the future.")
        return normalized


class InvitationResponse(BaseModel):
    """Non-secret invitation metadata returned on listing and revocation (never exposes code_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    label: str | None
    created_by_user_id: int | None
    max_uses: int | None
    used_count: int
    expires_at: datetime | None
    is_active: bool
    created_at: datetime

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_expired(self) -> bool:
        """Return whether the invitation expiration timestamp has elapsed."""
        if self.expires_at is None:
            return False
        exp = (
            self.expires_at.replace(tzinfo=UTC)
            if self.expires_at.tzinfo is None
            else self.expires_at.astimezone(UTC)
        )
        return exp <= datetime.now(UTC)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_exhausted(self) -> bool:
        """Return whether the invitation reached its optional max_uses limit."""
        return self.max_uses is not None and self.used_count >= self.max_uses


class InvitationCreatedResponse(InvitationResponse):
    """One-time creation response revealing the plaintext invitation code once."""

    invitation_code: str
