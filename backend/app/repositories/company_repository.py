"""Data-access queries for Company records."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.company import Company
from app.repositories.common import escape_like_term, paginate_select


def get_by_id(db: Session, company_id: int) -> Company | None:
    """Return a Company by primary key, or None if not found."""
    return db.get(Company, company_id)


def get_by_id_for_update(db: Session, company_id: int) -> Company | None:
    """Lock and return a Company row by primary key, or None if not found."""
    stmt = select(Company).where(Company.id == company_id).with_for_update()
    return db.scalar(stmt)


def get_by_name_ci(db: Session, name: str) -> Company | None:
    """Return a Company matching name case-insensitively, or None if not found."""
    normalized_name = name.strip().lower()
    stmt = select(Company).where(func.lower(Company.name) == normalized_name)
    return db.scalar(stmt)


def list_filtered(
    db: Session,
    *,
    search: str | None = None,
    is_active: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[Company], int]:
    """Return paginated Companies filtered by search term and active status."""
    stmt = select(Company)
    if is_active is not None:
        stmt = stmt.where(Company.is_active.is_(is_active))
    if search is not None and search.strip():
        pattern = escape_like_term(search.strip())
        stmt = stmt.where(
            or_(
                Company.name.ilike(pattern, escape="\\"),
                Company.domain.ilike(pattern, escape="\\"),
                Company.industry.ilike(pattern, escape="\\"),
            )
        )
    stmt = stmt.order_by(Company.name.asc(), Company.id.asc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


def create(
    db: Session,
    *,
    name: str,
    domain: str | None = None,
    industry: str | None = None,
    phone: str | None = None,
    notes: str | None = None,
    is_active: bool = True,
) -> Company:
    """Insert a new Company row and flush to assign its database identity."""
    company = Company(
        name=name,
        domain=domain,
        industry=industry,
        phone=phone,
        notes=notes,
        is_active=is_active,
    )
    db.add(company)
    db.flush()
    return company
