"""Pydantic v2 schemas for Ticket requests and role-separated responses."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import (
    AiClassificationSource,
    AssignmentType,
    SentimentLabel,
    StatusChangeSource,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.schemas.auth import TrimmedStr
from app.schemas.common import OptionalTrimmedStr


StrictVersionInt = Annotated[int, Field(strict=True, ge=1)]


class TicketCompanySummary(BaseModel):
    """Minimal Company summary embedded in Ticket responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class TicketContactSummary(BaseModel):
    """Customer-safe Contact summary excluding CRM email addresses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str


class TicketStaffContactSummary(TicketContactSummary):
    """Staff-only Contact summary including CRM email address."""

    email: str


class TicketUserSummary(BaseModel):
    """Minimal safe User summary embedded in Ticket and history responses."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: str
    role: UserRole


class CustomerTicketCreateRequest(BaseModel):
    """Strict Customer portal ticket payload forbidding ownership or server fields."""

    model_config = ConfigDict(extra="forbid")

    title: TrimmedStr = Field(..., min_length=3, max_length=200)
    description: TrimmedStr = Field(..., min_length=5, max_length=10000)
    category: TicketCategory
    priority: TicketPriority


class TicketCreateRequest(CustomerTicketCreateRequest):
    """Ticket creation payload supporting optional staff-assisted contact selection."""

    contact_id: int | None = Field(default=None, gt=0)
    company_id: int | None = Field(default=None, gt=0)


class TicketUpdateRequest(BaseModel):
    """Optimistic-concurrency partial update payload for editable ticket fields."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt
    title: TrimmedStr | None = Field(default=None, min_length=3, max_length=200)
    description: TrimmedStr | None = Field(default=None, min_length=5, max_length=10000)
    category: TicketCategory | None = None
    priority: TicketPriority | None = None

    @model_validator(mode="after")
    def validate_fields(self) -> TicketUpdateRequest:
        """Require at least one non-version field and forbid explicit null updates."""
        mutable_fields = self.model_fields_set - {"version"}
        if not mutable_fields:
            raise ValueError(
                "At least one ticket field must be provided alongside version."
            )
        for field_name in mutable_fields:
            if getattr(self, field_name) is None:
                raise ValueError(f"{field_name} cannot be null.")
        return self


class TicketStatusTransitionRequest(BaseModel):
    """Optimistic-concurrency status transition payload."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt
    status: TicketStatus
    note: OptionalTrimmedStr = Field(default=None, max_length=255)


class TicketReopenRequest(BaseModel):
    """Optimistic-concurrency payload for reopening a Resolved ticket within 7 days."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt
    reason: OptionalTrimmedStr = Field(default=None, max_length=255)


class TicketAssignRequest(BaseModel):
    """Optimistic-concurrency payload for Team Lead/Admin manual ticket assignment."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt
    assigned_to_id: int = Field(..., gt=0)


class TicketSummaryResponse(BaseModel):
    """Customer-safe ticket summary excluding AI, sentiment, and escalation fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    contact_id: int
    created_by_user_id: int
    assigned_to_id: int | None
    title: str
    category: TicketCategory
    priority: TicketPriority
    status: TicketStatus
    version: int
    first_response_due_at: datetime
    resolution_due_at: datetime
    sla_paused_at: datetime | None
    first_responded_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    company: TicketCompanySummary | None = None
    contact: TicketContactSummary | None = None
    assigned_to_user: TicketUserSummary | None = None


class TicketStaffSummaryResponse(TicketSummaryResponse):
    """Internal staff summary including contact email, breach flags, escalation, and urgency."""

    contact: TicketStaffContactSummary | None = None
    first_response_breached_at: datetime | None
    resolution_breached_at: datetime | None
    escalated_at: datetime | None
    is_urgent_or_angry: bool


class TicketCustomerDetailResponse(TicketSummaryResponse):
    """Customer-safe ticket detail excluding AI, sentiment, breach, and escalation fields."""

    description: str
    first_response_target_minutes: int
    resolution_target_minutes: int
    waiting_paused_seconds: int
    resolved_paused_seconds: int


class TicketStaffDetailResponse(TicketCustomerDetailResponse):
    """Internal staff ticket detail exposing contact email, SLA breach/notification, and AI metadata."""

    contact: TicketStaffContactSummary | None = None
    sla_policy_id: int | None
    first_response_breached_at: datetime | None
    resolution_breached_at: datetime | None
    first_response_breach_notified_at: datetime | None
    resolution_breach_notified_at: datetime | None
    escalated_at: datetime | None
    ai_predicted_category: TicketCategory | None
    ai_predicted_priority: TicketPriority | None
    ai_category_confidence: float | None
    ai_priority_confidence: float | None
    ai_classification_source: AiClassificationSource | None
    ai_priority_classification_source: AiClassificationSource | None = None
    ai_sentiment_label: SentimentLabel | None
    ai_sentiment_score: float | None
    is_urgent_or_angry: bool
    ai_category_reviewed: bool
    ai_priority_reviewed: bool
    ai_category_overridden: bool
    ai_priority_overridden: bool
    ai_sentiment_reviewed: bool = False
    ai_sentiment_overridden: bool = False


class TicketStatusHistoryResponse(BaseModel):
    """Chronological ticket status transition record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    from_status: TicketStatus | None
    to_status: TicketStatus
    changed_by_user_id: int | None
    changed_by_user: TicketUserSummary | None = None
    change_source: StatusChangeSource
    note: str | None
    created_at: datetime


class TicketAssignmentResponse(BaseModel):
    """Ticket assignment and reassignment interval record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    assigned_to_id: int
    assigned_by_user_id: int | None
    assigned_to_user: TicketUserSummary | None = None
    assigned_by_user: TicketUserSummary | None = None
    assignment_type: AssignmentType
    assigned_at: datetime
    ended_at: datetime | None


class TicketSlaPauseResponse(BaseModel):
    """Waiting-on-Customer SLA pause interval record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    ticket_id: int
    paused_at: datetime
    resumed_at: datetime | None
    duration_seconds: int | None
    paused_by_user_id: int | None
    resumed_by_user_id: int | None
    created_at: datetime
