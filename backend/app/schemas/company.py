"""Pydantic v2 schemas for Company creation, updates, and responses."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.auth import TrimmedStr
from app.schemas.common import OptionalTrimmedStr


class CompanyCreateRequest(BaseModel):
    """Payload for creating a client organization (Admin and Team Lead)."""

    model_config = ConfigDict(extra="forbid")

    name: TrimmedStr = Field(..., min_length=2, max_length=150)
    domain: OptionalTrimmedStr = Field(default=None, max_length=150)
    industry: OptionalTrimmedStr = Field(default=None, max_length=100)
    phone: OptionalTrimmedStr = Field(default=None, max_length=30)
    notes: OptionalTrimmedStr = Field(default=None, max_length=2000)
    is_active: bool = True


class CompanyUpdateRequest(BaseModel):
    """Partial update payload for an existing company (Admin and Team Lead)."""

    model_config = ConfigDict(extra="forbid")

    name: TrimmedStr | None = Field(default=None, min_length=2, max_length=150)
    domain: OptionalTrimmedStr = Field(default=None, max_length=150)
    industry: OptionalTrimmedStr = Field(default=None, max_length=100)
    phone: OptionalTrimmedStr = Field(default=None, max_length=30)
    notes: OptionalTrimmedStr = Field(default=None, max_length=2000)
    is_active: bool | None = None

    @model_validator(mode="after")
    def validate_non_empty_patch(self) -> CompanyUpdateRequest:
        """Require at least one field and block explicit null for non-nullable columns."""
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided to update a company.")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Company name cannot be null.")
        if "is_active" in self.model_fields_set and self.is_active is None:
            raise ValueError("is_active cannot be null.")
        return self


class CompanyResponse(BaseModel):
    """Publicly safe representation of a Company record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    domain: str | None
    industry: str | None
    phone: str | None
    notes: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
