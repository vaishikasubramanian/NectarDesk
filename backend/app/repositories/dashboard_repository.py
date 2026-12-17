"""Efficient aggregate SQLAlchemy 2 queries for role-scoped analytics dashboards."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.company import Company
from app.models.enums import TicketStatus, UserRole
from app.models.ticket import Ticket
from app.models.user import User

_CLOSED_OR_RESOLVED = (
    TicketStatus.RESOLVED.value,
    TicketStatus.CLOSED.value,
)


@dataclass(frozen=True)
class TicketAggregateStats:
    """Single-query ticket counts, status totals, SLA compliance, and active resolution average."""

    total_tickets: int
    open_tickets: int
    unassigned_tickets: int
    overdue_tickets: int
    breached_tickets: int
    first_response_breached_tickets: int
    resolution_breached_tickets: int
    escalated_tickets: int
    urgent_or_angry_open_tickets: int
    sla_non_compliant_tickets: int
    avg_resolution_minutes: float | None
    status_counts: dict[str, int]


@dataclass(frozen=True)
class AgentWorkloadRow:
    """Aggregated workload row for one Support Agent."""

    agent_id: int
    full_name: str
    email: str
    is_active: bool
    is_available_for_assignment: bool
    assigned_tickets: int
    open_tickets: int
    resolved_tickets: int
    breached_tickets: int


@dataclass(frozen=True)
class CompanyTicketOverviewRow:
    """Aggregated company ticket summary row for Admin dashboard."""

    company_id: int
    company_name: str
    is_active: bool
    total_tickets: int
    open_tickets: int
    breached_tickets: int


def _scope_ticket_conditions(
    *,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
) -> list[Any]:
    """Build SQL WHERE conditions enforcing company or agent ownership."""
    conditions: list[Any] = []
    if company_id is not None:
        conditions.append(Ticket.company_id == company_id)
    if assigned_to_id is not None:
        conditions.append(Ticket.assigned_to_id == assigned_to_id)
    return conditions


def _persisted_breach_expr() -> Any:
    return or_(
        Ticket.first_response_breached_at.is_not(None),
        Ticket.resolution_breached_at.is_not(None),
    )


def _open_overdue_expr(now: datetime) -> Any:
    """Active non-paused tickets past an open SLA deadline or already breached."""
    is_open = Ticket.status.notin_(_CLOSED_OR_RESOLVED)
    past_due_unpaused = and_(
        Ticket.sla_paused_at.is_(None),
        or_(
            and_(
                Ticket.first_responded_at.is_(None),
                Ticket.first_response_due_at < now,
            ),
            and_(
                Ticket.resolved_at.is_(None),
                Ticket.resolution_due_at < now,
            ),
        ),
    )
    return and_(
        is_open,
        or_(
            past_due_unpaused,
            and_(Ticket.sla_paused_at.is_(None), _persisted_breach_expr()),
        ),
    )


def _sla_non_compliant_expr(now: datetime) -> Any:
    """True when a ticket breached, completed late (pause-adjusted), or is actively overdue."""
    return or_(
        _persisted_breach_expr(),
        and_(
            Ticket.first_responded_at.is_not(None),
            Ticket.first_responded_at > Ticket.first_response_due_at,
        ),
        and_(
            Ticket.resolved_at.is_not(None),
            Ticket.resolved_at > Ticket.resolution_due_at,
        ),
        _open_overdue_expr(now),
    )


def get_ticket_aggregate_stats(
    db: Session,
    *,
    now: datetime,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
) -> TicketAggregateStats:
    """Compute core dashboard ticket metrics and pause-adjusted resolution time in one query."""
    is_open = Ticket.status.notin_(_CLOSED_OR_RESOLVED)
    is_breached = _persisted_breach_expr()
    is_overdue = _open_overdue_expr(now)
    is_non_compliant = _sla_non_compliant_expr(now)

    active_resolution_seconds = func.greatest(
        0.0,
        func.extract("epoch", Ticket.resolved_at - Ticket.sla_started_at)
        - Ticket.waiting_paused_seconds
        - Ticket.resolved_paused_seconds,
    )

    stmt = select(
        func.count(Ticket.id).label("total_tickets"),
        func.count(case((is_open, 1))).label("open_tickets"),
        func.count(case((and_(is_open, Ticket.assigned_to_id.is_(None)), 1))).label(
            "unassigned_tickets"
        ),
        func.count(case((is_overdue, 1))).label("overdue_tickets"),
        func.count(case((is_breached, 1))).label("breached_tickets"),
        func.count(case((Ticket.first_response_breached_at.is_not(None), 1))).label(
            "first_response_breached_tickets"
        ),
        func.count(case((Ticket.resolution_breached_at.is_not(None), 1))).label(
            "resolution_breached_tickets"
        ),
        func.count(case((Ticket.escalated_at.is_not(None), 1))).label(
            "escalated_tickets"
        ),
        func.count(
            case((and_(is_open, Ticket.is_urgent_or_angry.is_(True)), 1))
        ).label("urgent_or_angry_open_tickets"),
        func.count(case((is_non_compliant, 1))).label("sla_non_compliant_tickets"),
        func.avg(
            case((Ticket.resolved_at.is_not(None), active_resolution_seconds))
        ).label("avg_resolution_seconds"),
        func.count(case((Ticket.status == TicketStatus.NEW.value, 1))).label("status_new"),
        func.count(case((Ticket.status == TicketStatus.OPEN.value, 1))).label("status_open"),
        func.count(case((Ticket.status == TicketStatus.IN_PROGRESS.value, 1))).label(
            "status_in_progress"
        ),
        func.count(
            case((Ticket.status == TicketStatus.WAITING_ON_CUSTOMER.value, 1))
        ).label("status_waiting"),
        func.count(case((Ticket.status == TicketStatus.RESOLVED.value, 1))).label(
            "status_resolved"
        ),
        func.count(case((Ticket.status == TicketStatus.CLOSED.value, 1))).label(
            "status_closed"
        ),
    )

    conditions = _scope_ticket_conditions(
        company_id=company_id,
        assigned_to_id=assigned_to_id,
    )
    if conditions:
        stmt = stmt.where(*conditions)

    row = db.execute(stmt).one()
    avg_seconds = row.avg_resolution_seconds
    avg_minutes = round(float(avg_seconds) / 60.0, 1) if avg_seconds is not None else None

    return TicketAggregateStats(
        total_tickets=int(row.total_tickets or 0),
        open_tickets=int(row.open_tickets or 0),
        unassigned_tickets=int(row.unassigned_tickets or 0),
        overdue_tickets=int(row.overdue_tickets or 0),
        breached_tickets=int(row.breached_tickets or 0),
        first_response_breached_tickets=int(row.first_response_breached_tickets or 0),
        resolution_breached_tickets=int(row.resolution_breached_tickets or 0),
        escalated_tickets=int(row.escalated_tickets or 0),
        urgent_or_angry_open_tickets=int(row.urgent_or_angry_open_tickets or 0),
        sla_non_compliant_tickets=int(row.sla_non_compliant_tickets or 0),
        avg_resolution_minutes=avg_minutes,
        status_counts={
            TicketStatus.NEW.value: int(row.status_new or 0),
            TicketStatus.OPEN.value: int(row.status_open or 0),
            TicketStatus.IN_PROGRESS.value: int(row.status_in_progress or 0),
            TicketStatus.WAITING_ON_CUSTOMER.value: int(row.status_waiting or 0),
            TicketStatus.RESOLVED.value: int(row.status_resolved or 0),
            TicketStatus.CLOSED.value: int(row.status_closed or 0),
        },
    )


def get_priority_breakdown(
    db: Session,
    *,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
) -> dict[str, tuple[int, int]]:
    """Return {priority: (open_count, total_count)} via a single GROUP BY query."""
    is_open = Ticket.status.notin_(_CLOSED_OR_RESOLVED)
    stmt = select(
        Ticket.priority,
        func.count(case((is_open, 1))).label("open_count"),
        func.count(Ticket.id).label("total_count"),
    ).group_by(Ticket.priority)

    conditions = _scope_ticket_conditions(
        company_id=company_id,
        assigned_to_id=assigned_to_id,
    )
    if conditions:
        stmt = stmt.where(*conditions)

    rows = db.execute(stmt).all()
    return {
        row.priority: (int(row.open_count or 0), int(row.total_count or 0))
        for row in rows
    }


def list_recent_tickets(
    db: Session,
    *,
    company_id: int | None = None,
    assigned_to_id: int | None = None,
    limit: int = 5,
) -> list[Ticket]:
    """Return most recently updated tickets with company and assignee eager-loaded."""
    stmt = select(Ticket).options(
        selectinload(Ticket.company),
        selectinload(Ticket.assigned_to_user),
    )
    conditions = _scope_ticket_conditions(
        company_id=company_id,
        assigned_to_id=assigned_to_id,
    )
    if conditions:
        stmt = stmt.where(*conditions)

    stmt = stmt.order_by(Ticket.updated_at.desc(), Ticket.id.desc()).limit(limit)
    return list(db.scalars(stmt).all())


def list_agent_workloads(db: Session) -> list[AgentWorkloadRow]:
    """Aggregate assigned, open, resolved, and breached ticket counts per Support Agent."""
    is_open = Ticket.status.notin_(_CLOSED_OR_RESOLVED)
    is_resolved = Ticket.status.in_(_CLOSED_OR_RESOLVED)
    is_breached = _persisted_breach_expr()

    stmt = (
        select(
            User.id.label("agent_id"),
            User.full_name,
            User.email,
            User.is_active,
            User.is_available_for_assignment,
            func.count(Ticket.id).label("assigned_tickets"),
            func.count(case((is_open, 1))).label("open_tickets"),
            func.count(case((is_resolved, 1))).label("resolved_tickets"),
            func.count(case((is_breached, 1))).label("breached_tickets"),
        )
        .select_from(User)
        .outerjoin(Ticket, Ticket.assigned_to_id == User.id)
        .where(User.role == UserRole.SUPPORT_AGENT.value)
        .group_by(
            User.id,
            User.full_name,
            User.email,
            User.is_active,
            User.is_available_for_assignment,
        )
        .order_by(
            func.count(case((is_open, 1))).desc(),
            User.full_name.asc(),
            User.id.asc(),
        )
    )
    rows = db.execute(stmt).all()
    return [
        AgentWorkloadRow(
            agent_id=int(row.agent_id),
            full_name=row.full_name,
            email=row.email,
            is_active=bool(row.is_active),
            is_available_for_assignment=bool(row.is_available_for_assignment),
            assigned_tickets=int(row.assigned_tickets or 0),
            open_tickets=int(row.open_tickets or 0),
            resolved_tickets=int(row.resolved_tickets or 0),
            breached_tickets=int(row.breached_tickets or 0),
        )
        for row in rows
    ]


def get_company_overview(db: Session) -> tuple[int, int, list[CompanyTicketOverviewRow]]:
    """Aggregate system-wide company counts and per-company ticket totals in two queries."""
    company_counts_row = db.execute(
        select(
            func.count(Company.id).label("total_companies"),
            func.count(case((Company.is_active.is_(True), 1))).label("active_companies"),
        )
    ).one()

    is_open = Ticket.status.notin_(_CLOSED_OR_RESOLVED)
    is_breached = _persisted_breach_expr()

    per_company_stmt = (
        select(
            Company.id.label("company_id"),
            Company.name.label("company_name"),
            Company.is_active,
            func.count(Ticket.id).label("total_tickets"),
            func.count(case((is_open, 1))).label("open_tickets"),
            func.count(case((is_breached, 1))).label("breached_tickets"),
        )
        .select_from(Company)
        .outerjoin(Ticket, Ticket.company_id == Company.id)
        .group_by(Company.id, Company.name, Company.is_active)
        .order_by(
            func.count(case((is_open, 1))).desc(),
            func.count(Ticket.id).desc(),
            Company.name.asc(),
        )
        .limit(10)
    )
    rows = db.execute(per_company_stmt).all()
    overview_rows = [
        CompanyTicketOverviewRow(
            company_id=int(row.company_id),
            company_name=row.company_name,
            is_active=bool(row.is_active),
            total_tickets=int(row.total_tickets or 0),
            open_tickets=int(row.open_tickets or 0),
            breached_tickets=int(row.breached_tickets or 0),
        )
        for row in rows
    ]
    return (
        int(company_counts_row.total_companies or 0),
        int(company_counts_row.active_companies or 0),
        overview_rows,
    )
