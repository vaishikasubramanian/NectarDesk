"""Company management API endpoints (Support Agent read-only; Team Lead and Admin write)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_lead_or_admin, require_staff
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.company import (
    CompanyCreateRequest,
    CompanyResponse,
    CompanyUpdateRequest,
)
from app.services import company_service

router = APIRouter(prefix="/companies", tags=["Companies"])


@router.get(
    "",
    response_model=PaginatedResponse[CompanyResponse],
    status_code=status.HTTP_200_OK,
    summary="List companies with optional search and active filters",
)
def list_companies(
    search: str | None = Query(default=None, max_length=150),
    is_active: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> PaginatedResponse[CompanyResponse]:
    """Return paginated companies visible to internal support staff."""
    return company_service.list_companies(
        db,
        search=search,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=CompanyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new client company",
)
def create_company(
    payload: CompanyCreateRequest,
    _current_user: User = Depends(require_lead_or_admin),
    db: Session = Depends(get_db),
) -> CompanyResponse:
    """Create a company record (Team Lead and Admin only)."""
    return company_service.create_company(db, payload)


@router.get(
    "/{company_id}",
    response_model=CompanyResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a company by ID",
)
def get_company(
    company_id: int = Path(..., ge=1),
    _current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> CompanyResponse:
    """Return a single company record visible to internal support staff."""
    return company_service.get_company(db, company_id)


@router.patch(
    "/{company_id}",
    response_model=CompanyResponse,
    status_code=status.HTTP_200_OK,
    summary="Update a company's details or active status",
)
def update_company(
    payload: CompanyUpdateRequest,
    company_id: int = Path(..., ge=1),
    _current_user: User = Depends(require_lead_or_admin),
    db: Session = Depends(get_db),
) -> CompanyResponse:
    """Partially update an existing company record (Team Lead and Admin only)."""
    return company_service.update_company(db, company_id, payload)
