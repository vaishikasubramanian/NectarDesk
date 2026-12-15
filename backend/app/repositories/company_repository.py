"""Data-access queries for Company records."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.company import Company


def get_by_id(db: Session, company_id: int) -> Company | None:
    """Return a Company by primary key, or None if not found."""
    return db.get(Company, company_id)


def get_by_name_ci(db: Session, name: str) -> Company | None:
    """Return a Company matching name case-insensitively, or None if not found."""
    normalized_name = name.strip().lower()
    stmt = select(Company).where(func.lower(Company.name) == normalized_name)
    return db.scalar(stmt)
