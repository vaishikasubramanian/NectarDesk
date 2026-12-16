"""Ticket lifecycle, assignment, reopening, and comment API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status as http_status
from sqlalchemy.orm import Session

from app.api.deps import (
    get_current_user,
    get_db,
    require_lead_or_admin,
    require_roles,
    require_staff,
)
from app.models.enums import TicketCategory, TicketPriority, TicketStatus, UserRole
from app.models.user import User
from app.schemas.comment import (
    PublicCommentResponse,
    TicketCommentCreateRequest,
    TicketCommentResponse,
)
from app.schemas.common import PaginatedResponse
from app.schemas.ticket import (
    TicketAssignRequest,
    TicketCreateRequest,
    TicketCustomerDetailResponse,
    TicketReopenRequest,
    TicketStaffDetailResponse,
    TicketStaffSummaryResponse,
    TicketStatusTransitionRequest,
    TicketSummaryResponse,
    TicketUpdateRequest,
)
from app.services import assignment_service, comment_service, ticket_service

router = APIRouter(prefix="/tickets", tags=["Tickets"])

require_ticket_creators = require_roles(
    UserRole.CUSTOMER,
    UserRole.TEAM_LEAD,
    UserRole.ADMIN,
)


@router.post(
    "",
    response_model=TicketStaffDetailResponse | TicketCustomerDetailResponse,
    status_code=http_status.HTTP_201_CREATED,
    summary="Create a support ticket (Customer or Team Lead/Admin)",
)
def create_ticket(
    payload: TicketCreateRequest,
    current_user: User = Depends(require_ticket_creators),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse | TicketCustomerDetailResponse:
    """Create a ticket, run round-robin assignment, and return role-safe details."""
    return ticket_service.create_ticket(
        db,
        payload,
        acting_user=current_user,
    )


@router.get(
    "",
    response_model=(
        PaginatedResponse[TicketStaffSummaryResponse]
        | PaginatedResponse[TicketSummaryResponse]
    ),
    status_code=http_status.HTTP_200_OK,
    summary="List tickets with pagination, filters, and role-based scoping",
)
def list_tickets(
    company_id: int | None = Query(default=None, ge=1),
    assigned_to_id: int | None = Query(default=None, ge=1),
    unassigned_only: bool = Query(default=False),
    contact_id: int | None = Query(default=None, ge=1),
    status: TicketStatus | None = Query(default=None),
    priority: TicketPriority | None = Query(default=None),
    category: TicketCategory | None = Query(default=None),
    sla_breached: bool | None = Query(default=None),
    is_urgent_or_angry: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> (
    PaginatedResponse[TicketStaffSummaryResponse]
    | PaginatedResponse[TicketSummaryResponse]
):
    """List paginated tickets scoped strictly to the caller's role."""
    return ticket_service.list_tickets(
        db,
        acting_user=current_user,
        company_id=company_id,
        assigned_to_id=assigned_to_id,
        unassigned_only=unassigned_only,
        contact_id=contact_id,
        status=status,
        priority=priority,
        category=category,
        sla_breached=sla_breached,
        is_urgent_or_angry=is_urgent_or_angry,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{ticket_id}",
    response_model=TicketStaffDetailResponse | TicketCustomerDetailResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Retrieve ticket details with role isolation and lazy 7-day auto-close",
)
def get_ticket_detail(
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse | TicketCustomerDetailResponse:
    """Return a single ticket's detail view authorized for the caller's role."""
    return ticket_service.get_ticket_detail(
        db,
        ticket_id,
        acting_user=current_user,
    )


@router.patch(
    "/{ticket_id}",
    response_model=TicketStaffDetailResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Update editable ticket attributes with optimistic concurrency",
)
def update_ticket(
    payload: TicketUpdateRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse:
    """Update ticket title, description, category, or priority (internal staff only)."""
    return ticket_service.update_ticket(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.post(
    "/{ticket_id}/status",
    response_model=TicketStaffDetailResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Transition ticket status with SLA pause/resume and version check",
)
def transition_ticket_status(
    payload: TicketStatusTransitionRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse:
    """Transition a ticket along the approved workflow state machine (staff only)."""
    return ticket_service.transition_ticket_status(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.post(
    "/{ticket_id}/reopen",
    response_model=TicketStaffDetailResponse | TicketCustomerDetailResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Reopen a Resolved ticket within the 7-day reopen window",
)
def reopen_ticket(
    payload: TicketReopenRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse | TicketCustomerDetailResponse:
    """Reopen a Resolved ticket within 7 days or auto-close if expired."""
    return ticket_service.reopen_ticket(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.post(
    "/{ticket_id}/assign",
    response_model=TicketStaffDetailResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Manually assign or reassign a ticket to an active Support Agent",
)
def assign_ticket_manually(
    payload: TicketAssignRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_lead_or_admin),
    db: Session = Depends(get_db),
) -> TicketStaffDetailResponse:
    """Manually assign a ticket to any active Support Agent (Team Lead/Admin only)."""
    return assignment_service.assign_ticket_manually(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.post(
    "/{ticket_id}/comments",
    response_model=TicketCommentResponse | PublicCommentResponse,
    status_code=http_status.HTTP_201_CREATED,
    summary="Add a public comment or staff private internal note to a ticket",
)
def add_comment(
    payload: TicketCommentCreateRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TicketCommentResponse | PublicCommentResponse:
    """Post a public reply or staff-only internal note on an accessible ticket."""
    return comment_service.add_comment(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.get(
    "/{ticket_id}/comments",
    response_model=(
        PaginatedResponse[TicketCommentResponse]
        | PaginatedResponse[PublicCommentResponse]
    ),
    status_code=http_status.HTTP_200_OK,
    summary="List chronological ticket comments with internal-note isolation",
)
def list_comments(
    ticket_id: int = Path(..., ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> (
    PaginatedResponse[TicketCommentResponse]
    | PaginatedResponse[PublicCommentResponse]
):
    """Return paginated comments; Customers never receive private internal notes."""
    return comment_service.list_comments(
        db,
        ticket_id,
        acting_user=current_user,
        limit=limit,
        offset=offset,
    )
