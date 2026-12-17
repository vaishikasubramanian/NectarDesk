"""Pydantic v2 response schemas for role-scoped analytics dashboards."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Union

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import TicketCategory, TicketPriority, TicketStatus


class StatusCountItem(BaseModel):
    """Ticket count grouped by lifecycle status."""

    model_config = ConfigDict(extra="forbid")

    status: TicketStatus
    count: int = Field(ge=0)


class PriorityCountItem(BaseModel):
    """Ticket count grouped by priority across open and total tickets."""

    model_config = ConfigDict(extra="forbid")

    priority: TicketPriority
    open_count: int = Field(ge=0)
    total_count: int = Field(ge=0)


class CustomerRecentTicketItem(BaseModel):
    """Customer-safe recent ticket summary (strictly excludes AI/SLA/internal staff fields)."""

    model_config = ConfigDict(extra="forbid")

    id: int
    title: str
    category: TicketCategory
    priority: TicketPriority
    status: TicketStatus
    created_at: datetime
    updated_at: datetime


class StaffRecentTicketItem(BaseModel):
    """Staff recent ticket summary including assignment and SLA/urgency flags."""

    model_config = ConfigDict(extra="forbid")

    id: int
    title: str
    category: TicketCategory
    priority: TicketPriority
    status: TicketStatus
    company_name: str
    assigned_to_name: str | None = None
    is_overdue: bool
    is_breached: bool
    is_urgent_or_angry: bool
    created_at: datetime
    updated_at: datetime


class AgentWorkloadItem(BaseModel):
    """Aggregated ticket workload metrics for a Support Agent."""

    model_config = ConfigDict(extra="forbid")

    agent_id: int
    full_name: str
    email: str
    is_active: bool
    is_available_for_assignment: bool
    assigned_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    resolved_tickets: int = Field(ge=0)
    breached_tickets: int = Field(ge=0)


class CompanyTicketCountItem(BaseModel):
    """Per-company ticket overview metrics for Admin company-wide dashboard."""

    model_config = ConfigDict(extra="forbid")

    company_id: int
    company_name: str
    is_active: bool
    total_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    breached_tickets: int = Field(ge=0)


class CompanyOverviewSummary(BaseModel):
    """System-wide company overview included exclusively in Admin dashboard."""

    model_config = ConfigDict(extra="forbid")

    total_companies: int = Field(ge=0)
    active_companies: int = Field(ge=0)
    companies: list[CompanyTicketCountItem]


class CustomerDashboardResponse(BaseModel):
    """Customer Portal dashboard scoped strictly to the customer's company."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["Customer"] = "Customer"
    company_id: int
    company_name: str
    total_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    status_counts: list[StatusCountItem]
    priority_counts: list[PriorityCountItem]
    recent_tickets: list[CustomerRecentTicketItem]


class SupportAgentDashboardResponse(BaseModel):
    """Support Agent workload dashboard scoped strictly to assigned tickets."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["Support Agent"] = "Support Agent"
    total_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    overdue_tickets: int = Field(ge=0)
    breached_tickets: int = Field(ge=0)
    waiting_on_customer_tickets: int = Field(ge=0)
    urgent_or_angry_open_tickets: int = Field(ge=0)
    sla_compliance_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    sla_evaluated_tickets: int = Field(ge=0)
    sla_compliant_tickets: int = Field(ge=0)
    avg_resolution_minutes: float | None = Field(default=None, ge=0.0)
    status_counts: list[StatusCountItem]
    priority_counts: list[PriorityCountItem]
    recent_tickets: list[StaffRecentTicketItem]


class TeamLeadDashboardResponse(BaseModel):
    """Team Lead team-wide support analytics dashboard."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["Team Lead"] = "Team Lead"
    total_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    unassigned_tickets: int = Field(ge=0)
    overdue_tickets: int = Field(ge=0)
    breached_tickets: int = Field(ge=0)
    first_response_breached_tickets: int = Field(ge=0)
    resolution_breached_tickets: int = Field(ge=0)
    escalated_tickets: int = Field(ge=0)
    urgent_or_angry_open_tickets: int = Field(ge=0)
    sla_compliance_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    sla_evaluated_tickets: int = Field(ge=0)
    sla_compliant_tickets: int = Field(ge=0)
    avg_resolution_minutes: float | None = Field(default=None, ge=0.0)
    status_counts: list[StatusCountItem]
    priority_counts: list[PriorityCountItem]
    tickets_per_agent: list[AgentWorkloadItem]
    recent_tickets: list[StaffRecentTicketItem]


class AdminDashboardResponse(BaseModel):
    """Admin system-wide and company-wide analytics dashboard."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["Admin"] = "Admin"
    total_tickets: int = Field(ge=0)
    open_tickets: int = Field(ge=0)
    unassigned_tickets: int = Field(ge=0)
    overdue_tickets: int = Field(ge=0)
    breached_tickets: int = Field(ge=0)
    first_response_breached_tickets: int = Field(ge=0)
    resolution_breached_tickets: int = Field(ge=0)
    escalated_tickets: int = Field(ge=0)
    urgent_or_angry_open_tickets: int = Field(ge=0)
    sla_compliance_percent: float | None = Field(default=None, ge=0.0, le=100.0)
    sla_evaluated_tickets: int = Field(ge=0)
    sla_compliant_tickets: int = Field(ge=0)
    avg_resolution_minutes: float | None = Field(default=None, ge=0.0)
    status_counts: list[StatusCountItem]
    priority_counts: list[PriorityCountItem]
    tickets_per_agent: list[AgentWorkloadItem]
    company_overview: CompanyOverviewSummary
    recent_tickets: list[StaffRecentTicketItem]


DashboardResponse = Union[
    CustomerDashboardResponse,
    SupportAgentDashboardResponse,
    TeamLeadDashboardResponse,
    AdminDashboardResponse,
]
