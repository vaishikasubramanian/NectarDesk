"""Business service for role-scoped analytics dashboards (Customer, Agent, Lead, Admin)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError
from app.models.enums import TicketCategory, TicketPriority, TicketStatus, UserRole
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import company_repository, dashboard_repository
from app.schemas.dashboard import (
    AdminDashboardResponse,
    AgentWorkloadItem,
    CompanyOverviewSummary,
    CompanyTicketCountItem,
    CustomerDashboardResponse,
    CustomerRecentTicketItem,
    DashboardResponse,
    PriorityCountItem,
    StaffRecentTicketItem,
    StatusCountItem,
    SupportAgentDashboardResponse,
    TeamLeadDashboardResponse,
)

_STATUS_DISPLAY_ORDER: tuple[TicketStatus, ...] = (
    TicketStatus.NEW,
    TicketStatus.OPEN,
    TicketStatus.IN_PROGRESS,
    TicketStatus.WAITING_ON_CUSTOMER,
    TicketStatus.RESOLVED,
    TicketStatus.CLOSED,
)

_PRIORITY_DISPLAY_ORDER: tuple[TicketPriority, ...] = (
    TicketPriority.URGENT,
    TicketPriority.HIGH,
    TicketPriority.MEDIUM,
    TicketPriority.LOW,
)


def _build_status_counts(raw_counts: dict[str, int]) -> list[StatusCountItem]:
    """Return ordered counts for every lifecycle status, defaulting missing counts to zero."""
    return [
        StatusCountItem(status=status_enum, count=raw_counts.get(status_enum.value, 0))
        for status_enum in _STATUS_DISPLAY_ORDER
    ]


def _build_priority_counts(raw_counts: dict[str, tuple[int, int]]) -> list[PriorityCountItem]:
    """Return ordered open and total ticket counts across all four priorities."""
    return [
        PriorityCountItem(
            priority=priority_enum,
            open_count=raw_counts.get(priority_enum.value, (0, 0))[0],
            total_count=raw_counts.get(priority_enum.value, (0, 0))[1],
        )
        for priority_enum in _PRIORITY_DISPLAY_ORDER
    ]


def _compute_sla_compliance(
    *,
    total_tickets: int,
    non_compliant_tickets: int,
) -> tuple[float | None, int, int]:
    """Compute SLA compliance percentage and evaluated/compliant counts safely."""
    if total_tickets <= 0:
        return None, 0, 0
    compliant_tickets = max(0, total_tickets - non_compliant_tickets)
    compliance_percent = round((compliant_tickets / total_tickets) * 100.0, 1)
    return compliance_percent, total_tickets, compliant_tickets


def _serialize_customer_recent_ticket(ticket: Ticket) -> CustomerRecentTicketItem:
    """Serialize a recent ticket using strictly Customer-safe fields."""
    return CustomerRecentTicketItem(
        id=ticket.id,
        title=ticket.title,
        category=TicketCategory(ticket.category),
        priority=TicketPriority(ticket.priority),
        status=TicketStatus(ticket.status),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


def _is_ticket_overdue(ticket: Ticket, *, now: datetime) -> bool:
    """Return True if an open unpaused ticket is breached or past its due timestamp."""
    if ticket.status in (TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value):
        return False
    if ticket.sla_paused_at is not None:
        return False
    is_breached = (
        ticket.first_response_breached_at is not None
        or ticket.resolution_breached_at is not None
    )
    if is_breached:
        return True
    if ticket.first_responded_at is None and ticket.first_response_due_at < now:
        return True
    if ticket.resolved_at is None and ticket.resolution_due_at < now:
        return True
    return False


def _serialize_staff_recent_ticket(
    ticket: Ticket,
    *,
    now: datetime,
) -> StaffRecentTicketItem:
    """Serialize a recent ticket for internal staff dashboards."""
    is_breached = (
        ticket.first_response_breached_at is not None
        or ticket.resolution_breached_at is not None
    )
    return StaffRecentTicketItem(
        id=ticket.id,
        title=ticket.title,
        category=TicketCategory(ticket.category),
        priority=TicketPriority(ticket.priority),
        status=TicketStatus(ticket.status),
        company_name=ticket.company.name if ticket.company is not None else "Unknown",
        assigned_to_name=(
            ticket.assigned_to_user.full_name
            if ticket.assigned_to_user is not None
            else None
        ),
        is_overdue=_is_ticket_overdue(ticket, now=now),
        is_breached=is_breached,
        is_urgent_or_angry=bool(ticket.is_urgent_or_angry),
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


def get_dashboard(
    db: Session,
    *,
    acting_user: User,
    now: datetime | None = None,
) -> DashboardResponse:
    """Compute role- and tenant-scoped analytics dashboard for the authenticated user."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot access dashboard analytics.",
            code="INACTIVE_USER",
        )

    reference_now = (now or datetime.now(UTC)).astimezone(UTC)

    if acting_user.role == UserRole.CUSTOMER.value:
        if acting_user.company_id is None:
            raise ForbiddenError(
                "Customer account is not linked to a company.",
                code="COMPANY_REQUIRED",
            )
        company = company_repository.get_by_id(db, acting_user.company_id)
        if company is None or not company.is_active:
            raise ForbiddenError(
                "Your company account is inactive.",
                code="INACTIVE_COMPANY",
            )
        stats = dashboard_repository.get_ticket_aggregate_stats(
            db,
            now=reference_now,
            company_id=acting_user.company_id,
        )
        priority_map = dashboard_repository.get_priority_breakdown(
            db,
            company_id=acting_user.company_id,
        )
        recent = dashboard_repository.list_recent_tickets(
            db,
            company_id=acting_user.company_id,
            limit=5,
        )
        return CustomerDashboardResponse(
            company_id=company.id,
            company_name=company.name,
            total_tickets=stats.total_tickets,
            open_tickets=stats.open_tickets,
            status_counts=_build_status_counts(stats.status_counts),
            priority_counts=_build_priority_counts(priority_map),
            recent_tickets=[_serialize_customer_recent_ticket(t) for t in recent],
        )

    if acting_user.role == UserRole.SUPPORT_AGENT.value:
        stats = dashboard_repository.get_ticket_aggregate_stats(
            db,
            now=reference_now,
            assigned_to_id=acting_user.id,
        )
        priority_map = dashboard_repository.get_priority_breakdown(
            db,
            assigned_to_id=acting_user.id,
        )
        recent = dashboard_repository.list_recent_tickets(
            db,
            assigned_to_id=acting_user.id,
            limit=5,
        )
        compliance_pct, evaluated, compliant = _compute_sla_compliance(
            total_tickets=stats.total_tickets,
            non_compliant_tickets=stats.sla_non_compliant_tickets,
        )
        return SupportAgentDashboardResponse(
            total_tickets=stats.total_tickets,
            open_tickets=stats.open_tickets,
            overdue_tickets=stats.overdue_tickets,
            breached_tickets=stats.breached_tickets,
            waiting_on_customer_tickets=stats.status_counts.get(
                TicketStatus.WAITING_ON_CUSTOMER.value, 0
            ),
            urgent_or_angry_open_tickets=stats.urgent_or_angry_open_tickets,
            sla_compliance_percent=compliance_pct,
            sla_evaluated_tickets=evaluated,
            sla_compliant_tickets=compliant,
            avg_resolution_minutes=stats.avg_resolution_minutes,
            status_counts=_build_status_counts(stats.status_counts),
            priority_counts=_build_priority_counts(priority_map),
            recent_tickets=[
                _serialize_staff_recent_ticket(t, now=reference_now) for t in recent
            ],
        )

    if acting_user.role in (UserRole.TEAM_LEAD.value, UserRole.ADMIN.value):
        stats = dashboard_repository.get_ticket_aggregate_stats(db, now=reference_now)
        priority_map = dashboard_repository.get_priority_breakdown(db)
        recent = dashboard_repository.list_recent_tickets(db, limit=5)
        agent_rows = dashboard_repository.list_agent_workloads(db)
        compliance_pct, evaluated, compliant = _compute_sla_compliance(
            total_tickets=stats.total_tickets,
            non_compliant_tickets=stats.sla_non_compliant_tickets,
        )
        agent_items = [
            AgentWorkloadItem(
                agent_id=row.agent_id,
                full_name=row.full_name,
                email=row.email,
                is_active=row.is_active,
                is_available_for_assignment=row.is_available_for_assignment,
                assigned_tickets=row.assigned_tickets,
                open_tickets=row.open_tickets,
                resolved_tickets=row.resolved_tickets,
                breached_tickets=row.breached_tickets,
            )
            for row in agent_rows
        ]
        status_items = _build_status_counts(stats.status_counts)
        priority_items = _build_priority_counts(priority_map)
        recent_items = [
            _serialize_staff_recent_ticket(t, now=reference_now) for t in recent
        ]

        if acting_user.role == UserRole.TEAM_LEAD.value:
            return TeamLeadDashboardResponse(
                total_tickets=stats.total_tickets,
                open_tickets=stats.open_tickets,
                unassigned_tickets=stats.unassigned_tickets,
                overdue_tickets=stats.overdue_tickets,
                breached_tickets=stats.breached_tickets,
                first_response_breached_tickets=stats.first_response_breached_tickets,
                resolution_breached_tickets=stats.resolution_breached_tickets,
                escalated_tickets=stats.escalated_tickets,
                urgent_or_angry_open_tickets=stats.urgent_or_angry_open_tickets,
                sla_compliance_percent=compliance_pct,
                sla_evaluated_tickets=evaluated,
                sla_compliant_tickets=compliant,
                avg_resolution_minutes=stats.avg_resolution_minutes,
                status_counts=status_items,
                priority_counts=priority_items,
                tickets_per_agent=agent_items,
                recent_tickets=recent_items,
            )

        total_companies, active_companies, company_rows = (
            dashboard_repository.get_company_overview(db)
        )
        company_overview = CompanyOverviewSummary(
            total_companies=total_companies,
            active_companies=active_companies,
            companies=[
                CompanyTicketCountItem(
                    company_id=row.company_id,
                    company_name=row.company_name,
                    is_active=row.is_active,
                    total_tickets=row.total_tickets,
                    open_tickets=row.open_tickets,
                    breached_tickets=row.breached_tickets,
                )
                for row in company_rows
            ],
        )
        return AdminDashboardResponse(
            total_tickets=stats.total_tickets,
            open_tickets=stats.open_tickets,
            unassigned_tickets=stats.unassigned_tickets,
            overdue_tickets=stats.overdue_tickets,
            breached_tickets=stats.breached_tickets,
            first_response_breached_tickets=stats.first_response_breached_tickets,
            resolution_breached_tickets=stats.resolution_breached_tickets,
            escalated_tickets=stats.escalated_tickets,
            urgent_or_angry_open_tickets=stats.urgent_or_angry_open_tickets,
            sla_compliance_percent=compliance_pct,
            sla_evaluated_tickets=evaluated,
            sla_compliant_tickets=compliant,
            avg_resolution_minutes=stats.avg_resolution_minutes,
            status_counts=status_items,
            priority_counts=priority_items,
            tickets_per_agent=agent_items,
            company_overview=company_overview,
            recent_tickets=recent_items,
        )

    raise ForbiddenError(
        "Unsupported role for dashboard analytics.",
        code="INSUFFICIENT_PERMISSIONS",
    )
