"""Pydantic v2 schemas for priority-based SLA policy management."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import TicketPriority
from app.schemas.ticket import TicketUserSummary

StrictMinutesInt = Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class SlaPolicyUpdateRequest(BaseModel):
    """Admin-only partial update payload for priority SLA target minutes."""

    model_config = ConfigDict(extra="forbid")

    first_response_minutes: StrictMinutesInt | None = None
    resolution_minutes: StrictMinutesInt | None = None

    @model_validator(mode="after")
    def validate_targets(self) -> SlaPolicyUpdateRequest:
        """Require at least one non-null field and enforce resolution >= first_response."""
        if not self.model_fields_set:
            raise ValueError("At least one SLA target field must be provided.")
        if (
            "first_response_minutes" in self.model_fields_set
            and self.first_response_minutes is None
        ):
            raise ValueError("first_response_minutes cannot be null.")
        if (
            "resolution_minutes" in self.model_fields_set
            and self.resolution_minutes is None
        ):
            raise ValueError("resolution_minutes cannot be null.")
        if (
            self.first_response_minutes is not None
            and self.resolution_minutes is not None
            and self.resolution_minutes < self.first_response_minutes
        ):
            raise ValueError(
                "resolution_minutes must be greater than or equal to first_response_minutes."
            )
        return self


class SlaPolicyResponse(BaseModel):
    """Serialized SLA policy configuration with last-updated audit metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    priority: TicketPriority
    first_response_minutes: int
    resolution_minutes: int
    updated_by_user_id: int | None
    updated_at: datetime
    updated_by_user: TicketUserSummary | None = None
