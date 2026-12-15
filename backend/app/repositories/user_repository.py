"""Data-access queries for User records."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.models.enums import UserRole
from app.models.user import User


def get_by_id(db: Session, user_id: int) -> User | None:
    """Return a User by primary key, or None if not found."""
    return db.get(User, user_id)


def get_by_id_with_company(db: Session, user_id: int) -> User | None:
    """Return a User by primary key with its optional Company relationship eager-loaded."""
    stmt = (
        select(User)
        .options(joinedload(User.company))
        .where(User.id == user_id)
    )
    return db.scalar(stmt)


def get_by_email_ci(db: Session, email: str) -> User | None:
    """Return a User matching email case-insensitively with optional Company eager-loaded."""
    normalized_email = email.strip().lower()
    stmt = (
        select(User)
        .options(joinedload(User.company))
        .where(func.lower(User.email) == normalized_email)
    )
    return db.scalar(stmt)


def create(
    db: Session,
    *,
    company_id: int | None,
    full_name: str,
    email: str,
    password_hash: str,
    role: UserRole | str,
    is_active: bool = True,
    is_available_for_assignment: bool = True,
) -> User:
    """Insert a new User row and flush to assign its database identity."""
    user = User(
        company_id=company_id,
        full_name=full_name,
        email=email,
        password_hash=password_hash,
        role=UserRole(role).value,
        is_active=is_active,
        is_available_for_assignment=is_available_for_assignment,
    )
    db.add(user)
    db.flush()
    return user
