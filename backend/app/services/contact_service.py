"""Business services for CRM Contact creation, search/listing, retrieval, and updates."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleError, ConflictError, NotFoundError
from app.repositories import company_repository, contact_repository
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.contact import (
    ContactCreateRequest,
    ContactResponse,
    ContactUpdateRequest,
)


def _extract_constraint_name(exc: IntegrityError) -> str | None:
    """Extract the PostgreSQL constraint/index name from a SQLAlchemy IntegrityError."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return None


def create_contact(db: Session, payload: ContactCreateRequest) -> ContactResponse:
    """Create a CRM Contact under an active Company while guarding email uniqueness."""
    company = company_repository.get_by_id_for_update(db, payload.company_id)
    if company is None:
        db.rollback()
        raise NotFoundError("Company not found.")
    if not company.is_active:
        db.rollback()
        raise BusinessRuleError(
            "Cannot create a contact for an inactive company.",
            code="INACTIVE_COMPANY",
        )

    normalized_email = payload.email.strip().lower()
    if (
        contact_repository.get_by_company_and_email_ci(
            db,
            company.id,
            normalized_email,
        )
        is not None
    ):
        db.rollback()
        raise ConflictError("A contact with this email already exists for this company.")

    try:
        contact = contact_repository.create(
            db,
            company_id=company.id,
            full_name=payload.full_name,
            email=normalized_email,
            user_id=None,
            phone=payload.phone,
            job_title=payload.job_title,
            is_active=payload.is_active,
        )
        db.commit()
        db.refresh(contact)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_contacts_company_email_lower":
            raise ConflictError(
                "A contact with this email already exists for this company."
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise

    return ContactResponse.model_validate(contact)


def list_contacts(
    db: Session,
    *,
    company_id: int | None = None,
    is_active: bool | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[ContactResponse]:
    """List paginated Contacts matching optional company, active status, or search filters."""
    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = contact_repository.list_filtered(
        db,
        company_id=company_id,
        is_active=is_active,
        search=search,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[ContactResponse](
        items=[ContactResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_contact(db: Session, contact_id: int) -> ContactResponse:
    """Retrieve a single Contact record by ID or raise 404 NotFoundError."""
    contact = contact_repository.get_by_id(db, contact_id)
    if contact is None:
        raise NotFoundError("Contact not found.")
    return ContactResponse.model_validate(contact)


def update_contact(
    db: Session,
    contact_id: int,
    payload: ContactUpdateRequest,
) -> ContactResponse:
    """Update a Contact atomically while keeping linked User state strictly separate."""
    contact = contact_repository.get_by_id_for_update(db, contact_id)
    if contact is None:
        db.rollback()
        raise NotFoundError("Contact not found.")

    if "email" in payload.model_fields_set and payload.email is not None:
        normalized_email = payload.email.strip().lower()
        if normalized_email != contact.email.strip().lower():
            existing = contact_repository.get_by_company_and_email_ci(
                db,
                contact.company_id,
                normalized_email,
            )
            if existing is not None and existing.id != contact.id:
                db.rollback()
                raise ConflictError(
                    "A contact with this email already exists for this company."
                )

    try:
        for field_name in payload.model_fields_set:
            value = getattr(payload, field_name)
            if field_name == "email" and isinstance(value, str):
                value = value.strip().lower()
            setattr(contact, field_name, value)

        db.commit()
        db.refresh(contact)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_contacts_company_email_lower":
            raise ConflictError(
                "A contact with this email already exists for this company."
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise

    return ContactResponse.model_validate(contact)
