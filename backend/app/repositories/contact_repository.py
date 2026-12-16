"""Data-access queries for Contact records."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.contact import Contact
from app.repositories.common import escape_like_term, paginate_select


def get_by_id(db: Session, contact_id: int) -> Contact | None:
    """Return a Contact by primary key, or None if not found."""
    return db.get(Contact, contact_id)


def get_by_id_for_update(db: Session, contact_id: int) -> Contact | None:
    """Lock and return a Contact row by primary key with Company eager-loaded."""
    stmt = (
        select(Contact)
        .options(selectinload(Contact.company))
        .where(Contact.id == contact_id)
        .with_for_update()
    )
    return db.scalar(stmt)


def get_by_company_and_email_ci(
    db: Session,
    company_id: int,
    email: str,
) -> Contact | None:
    """Return a Contact scoped to company_id matching email case-insensitively."""
    normalized_email = email.strip().lower()
    stmt = select(Contact).where(
        Contact.company_id == company_id,
        func.lower(Contact.email) == normalized_email,
    )
    return db.scalar(stmt)


def get_by_user_id(db: Session, user_id: int) -> Contact | None:
    """Return the Contact linked to user_id, or None if not found."""
    stmt = select(Contact).where(Contact.user_id == user_id)
    return db.scalar(stmt)


def list_filtered(
    db: Session,
    *,
    company_id: int | None = None,
    is_active: bool | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Contact], int]:
    """Return paginated Contacts filtered by company, active state, or search term."""
    stmt = select(Contact)
    if company_id is not None:
        stmt = stmt.where(Contact.company_id == company_id)
    if is_active is not None:
        stmt = stmt.where(Contact.is_active.is_(is_active))
    if search is not None and search.strip():
        pattern = escape_like_term(search.strip())
        stmt = stmt.where(
            or_(
                Contact.full_name.ilike(pattern, escape="\\"),
                Contact.email.ilike(pattern, escape="\\"),
                Contact.phone.ilike(pattern, escape="\\"),
                Contact.job_title.ilike(pattern, escape="\\"),
            )
        )
    stmt = stmt.order_by(Contact.full_name.asc(), Contact.id.asc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


def create(
    db: Session,
    *,
    company_id: int,
    full_name: str,
    email: str,
    user_id: int | None = None,
    phone: str | None = None,
    job_title: str | None = None,
    is_active: bool = True,
) -> Contact:
    """Insert a new Contact row and flush to assign its database identity."""
    contact = Contact(
        company_id=company_id,
        user_id=user_id,
        full_name=full_name,
        email=email,
        phone=phone,
        job_title=job_title,
        is_active=is_active,
    )
    db.add(contact)
    db.flush()
    return contact
