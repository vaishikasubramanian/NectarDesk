"""Pydantic v2 schemas for CRM Contact creation, updates, and responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.auth import NormalizedEmail, TrimmedStr
from app.schemas.common import OptionalTrimmedStr


class ContactCreateRequest(BaseModel):
    """Payload for creating a CRM Contact linked to an active Company (Team Lead/Admin)."""

    model_config = ConfigDict(extra="forbid")

    company_id: int = Field(..., gt=0)
    full_name: TrimmedStr = Field(..., min_length=2, max_length=150)
    email: NormalizedEmail
    phone: OptionalTrimmedStr = Field(default=None, max_length=30)
    job_title: OptionalTrimmedStr = Field(default=None, max_length=100)
    is_active: bool = True


class ContactUpdateRequest(BaseModel):
    """Partial update payload for a CRM Contact (company_id and user_id are immutable)."""

    model_config = ConfigDict(extra="forbid")

    full_name: TrimmedStr | None = Field(default=None, min_length=2, max_length=150)
    email: NormalizedEmail | None = None
    phone: OptionalTrimmedStr = Field(default=None, max_length=30)
    job_title: OptionalTrimmedStr = Field(default=None, max_length=100)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_non_empty_and_non_null(self) -> ContactUpdateRequest:
        """Require at least one field and reject null values for non-nullable columns."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided to update a contact.")
        for non_null_field in ("full_name", "email", "is_active"):
            if (
                non_null_field in self.model_fields_set
                and getattr(self, non_null_field) is None
            ):
                raise ValueError(f"{non_null_field} cannot be null.")
        return self


class ContactResponse(BaseModel):
    """Publicly safe representation of a CRM Contact record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    user_id: int | None
    full_name: str
    email: str
    phone: str | None
    job_title: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
