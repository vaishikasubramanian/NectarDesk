"""Data-access queries for Contact records."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.contact import Contact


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


def create(
    db: Session,
    *,
    company_id: int,
    full_name: str,
    email: str,
    user_id: int | None = None,
    phone: str | None = None,
    job_title: str | None = None,
) -> Contact:
    """Insert a new Contact row and flush to assign its database identity."""
    contact = Contact(
        company_id=company_id,
        user_id=user_id,
        full_name=full_name,
        email=email,
        phone=phone,
        job_title=job_title,
    )
    db.add(contact)
    db.flush()
    return contact
