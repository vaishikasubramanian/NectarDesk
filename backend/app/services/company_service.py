"""Business services for Company creation, search/listing, retrieval, and updates."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.repositories import company_repository
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.company import (
    CompanyCreateRequest,
    CompanyResponse,
    CompanyUpdateRequest,
)


def _extract_constraint_name(exc: IntegrityError) -> str | None:
    """Extract the PostgreSQL constraint/index name from a SQLAlchemy IntegrityError."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return None


def create_company(db: Session, payload: CompanyCreateRequest) -> CompanyResponse:
    """Create a new Company enforcing case-insensitive name uniqueness."""
    if company_repository.get_by_name_ci(db, payload.name) is not None:
        raise ConflictError("A company with this name already exists.")

    try:
        company = company_repository.create(
            db,
            name=payload.name,
            domain=payload.domain,
            industry=payload.industry,
            phone=payload.phone,
            notes=payload.notes,
            is_active=payload.is_active,
        )
        db.commit()
        db.refresh(company)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_companies_name_lower":
            raise ConflictError("A company with this name already exists.") from exc
        raise
    except Exception:
        db.rollback()
        raise

    return CompanyResponse.model_validate(company)


def list_companies(
    db: Session,
    *,
    search: str | None = None,
    is_active: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[CompanyResponse]:
    """List paginated Companies matching optional search and active filters."""
    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = company_repository.list_filtered(
        db,
        search=search,
        is_active=is_active,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[CompanyResponse](
        items=[CompanyResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_company(db: Session, company_id: int) -> CompanyResponse:
    """Retrieve a single Company by ID or raise 404 NotFoundError."""
    company = company_repository.get_by_id(db, company_id)
    if company is None:
        raise NotFoundError("Company not found.")
    return CompanyResponse.model_validate(company)


def update_company(
    db: Session,
    company_id: int,
    payload: CompanyUpdateRequest,
) -> CompanyResponse:
    """Update an existing Company atomically while guarding name uniqueness."""
    company = company_repository.get_by_id_for_update(db, company_id)
    if company is None:
        db.rollback()
        raise NotFoundError("Company not found.")

    if "name" in payload.model_fields_set and payload.name is not None:
        if payload.name.strip().lower() != company.name.strip().lower():
            existing = company_repository.get_by_name_ci(db, payload.name)
            if existing is not None and existing.id != company.id:
                db.rollback()
                raise ConflictError("A company with this name already exists.")

    try:
        for field_name in payload.model_fields_set:
            setattr(company, field_name, getattr(payload, field_name))

        db.commit()
        db.refresh(company)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_companies_name_lower":
            raise ConflictError("A company with this name already exists.") from exc
        raise
    except Exception:
        db.rollback()
        raise

    return CompanyResponse.model_validate(company)
