"""Data-access queries for User records."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models.enums import UserRole
from app.models.user import User
from app.repositories.common import escape_like_term, paginate_select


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


def get_by_id_for_update(db: Session, user_id: int) -> User | None:
    """Lock and return a User row by primary key with optional Company loaded."""
    stmt = (
        select(User)
        .options(selectinload(User.company))
        .where(User.id == user_id)
        .with_for_update()
    )
    return db.scalar(stmt)


def get_active_admin_ids_for_update(db: Session) -> list[int]:
    """Lock and return IDs of all currently active Admin accounts."""
    stmt = (
        select(User.id)
        .where(
            User.role == UserRole.ADMIN.value,
            User.is_active.is_(True),
        )
        .order_by(User.id.asc())
        .with_for_update()
    )
    return list(db.scalars(stmt).all())


def get_round_robin_eligible_agent_ids(db: Session) -> list[int]:
    """Return active and available Support Agent IDs ordered deterministically by id ASC."""
    stmt = (
        select(User.id)
        .where(
            User.role == UserRole.SUPPORT_AGENT.value,
            User.is_active.is_(True),
            User.is_available_for_assignment.is_(True),
        )
        .order_by(User.id.asc())
    )
    return list(db.scalars(stmt).all())


def get_active_support_agent_for_update(db: Session, user_id: int) -> User | None:
    """Lock and return an active Support Agent (even if unavailable for round-robin)."""
    stmt = (
        select(User)
        .where(
            User.id == user_id,
            User.role == UserRole.SUPPORT_AGENT.value,
            User.is_active.is_(True),
        )
        .with_for_update()
    )
    return db.scalar(stmt)


def get_active_team_lead_ids(db: Session) -> list[int]:
    """Return IDs of all currently active Team Lead accounts ordered by id ASC."""
    stmt = (
        select(User.id)
        .where(
            User.role == UserRole.TEAM_LEAD.value,
            User.is_active.is_(True),
        )
        .order_by(User.id.asc())
    )
    return list(db.scalars(stmt).all())


def get_by_email_ci(db: Session, email: str) -> User | None:
    """Return a User matching email case-insensitively with optional Company eager-loaded."""
    normalized_email = email.strip().lower()
    stmt = (
        select(User)
        .options(joinedload(User.company))
        .where(func.lower(User.email) == normalized_email)
    )
    return db.scalar(stmt)


def list_filtered(
    db: Session,
    *,
    role: UserRole | None = None,
    is_active: bool | None = None,
    is_available_for_assignment: bool | None = None,
    company_id: int | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[User], int]:
    """Return paginated Users filtered by role, status, availability, company, or search."""
    stmt = select(User)
    if role is not None:
        stmt = stmt.where(User.role == UserRole(role).value)
    if is_active is not None:
        stmt = stmt.where(User.is_active.is_(is_active))
    if is_available_for_assignment is not None:
        stmt = stmt.where(
            User.is_available_for_assignment.is_(is_available_for_assignment)
        )
    if company_id is not None:
        stmt = stmt.where(User.company_id == company_id)
    if search is not None and search.strip():
        pattern = escape_like_term(search.strip())
        stmt = stmt.where(
            or_(
                User.full_name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
            )
        )
    stmt = stmt.order_by(User.id.asc())
    return paginate_select(db, stmt, limit=limit, offset=offset)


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
