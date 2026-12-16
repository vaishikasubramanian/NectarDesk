"""CRM Contact API endpoints (Support Agent read-only; Team Lead and Admin write)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_lead_or_admin, require_staff
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.contact import (
    ContactCreateRequest,
    ContactResponse,
    ContactUpdateRequest,
)
from app.schemas.ticket import TicketStaffSummaryResponse
from app.services import contact_service, ticket_service

router = APIRouter(prefix="/contacts", tags=["Contacts"])


@router.get(
    "",
    response_model=PaginatedResponse[ContactResponse],
    status_code=status.HTTP_200_OK,
    summary="List CRM contacts with optional company, active, and search filters",
)
def list_contacts(
    company_id: int | None = Query(default=None, ge=1),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ContactResponse]:
    """Return paginated contacts visible to internal support staff."""
    return contact_service.list_contacts(
        db,
        company_id=company_id,
        is_active=is_active,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=ContactResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new CRM contact under an active company",
)
def create_contact(
    payload: ContactCreateRequest,
    _current_user: User = Depends(require_lead_or_admin),
    db: Session = Depends(get_db),
) -> ContactResponse:
    """Create a contact record (Team Lead and Admin only)."""
    return contact_service.create_contact(db, payload)


@router.get(
    "/{contact_id}",
    response_model=ContactResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a CRM contact by ID",
)
def get_contact(
    contact_id: int = Path(..., ge=1),
    _current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> ContactResponse:
    """Return a single contact record visible to internal support staff."""
    return contact_service.get_contact(db, contact_id)


@router.patch(
    "/{contact_id}",
    response_model=ContactResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a CRM contact's details or active status",
)
def update_contact(
    payload: ContactUpdateRequest,
    contact_id: int = Path(..., ge=1),
    _current_user: User = Depends(require_lead_or_admin),
    db: Session = Depends(get_db),
) -> ContactResponse:
    """Partially update an existing contact record (Team Lead and Admin only)."""
    return contact_service.update_contact(db, contact_id, payload)


@router.get(
    "/{contact_id}/tickets",
    response_model=PaginatedResponse[TicketStaffSummaryResponse],
    status_code=status.HTTP_200_OK,
    summary="List chronological ticket summaries for a CRM contact",
)
def list_contact_tickets(
    contact_id: int = Path(..., ge=1),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> PaginatedResponse[TicketStaffSummaryResponse]:
    """Return paginated ticket summaries linked to a contact (internal staff only)."""
    return ticket_service.list_contact_ticket_history(
        db,
        contact_id,
        acting_user=current_user,
        limit=limit,
        offset=offset,
    )
