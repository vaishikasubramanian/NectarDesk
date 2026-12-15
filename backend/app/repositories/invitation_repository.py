"""Data-access queries for hashed CompanyInvitation records."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.company_invitation import CompanyInvitation
from app.repositories.common import paginate_select


def get_by_code_hash_for_update(
    db: Session,
    code_hash: str,
) -> CompanyInvitation | None:
    """Lock and return a CompanyInvitation by code_hash with its Company eager-loaded."""
    stmt = (
        select(CompanyInvitation)
        .options(selectinload(CompanyInvitation.company))
        .where(CompanyInvitation.code_hash == code_hash)
        .with_for_update()
    )
    return db.scalar(stmt)


def get_by_id_for_update(
    db: Session,
    invitation_id: int,
) -> CompanyInvitation | None:
    """Lock and return a CompanyInvitation by primary key with its Company eager-loaded."""
    stmt = (
        select(CompanyInvitation)
        .options(selectinload(CompanyInvitation.company))
        .where(CompanyInvitation.id == invitation_id)
        .with_for_update()
    )
    return db.scalar(stmt)


def list_filtered(
    db: Session,
    *,
    company_id: int | None = None,
    is_active: bool | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[CompanyInvitation], int]:
    """Return paginated CompanyInvitations filtered by company_id and active state."""
    stmt = select(CompanyInvitation)
    if company_id is not None:
        stmt = stmt.where(CompanyInvitation.company_id == company_id)
    if is_active is not None:
        stmt = stmt.where(CompanyInvitation.is_active.is_(is_active))
    stmt = stmt.order_by(
        CompanyInvitation.created_at.desc(),
        CompanyInvitation.id.desc(),
    )
    return paginate_select(db, stmt, limit=limit, offset=offset)


def create(
    db: Session,
    *,
    company_id: int,
    code_hash: str,
    label: str | None = None,
    created_by_user_id: int | None = None,
    max_uses: int | None = None,
    expires_at: datetime | None = None,
    is_active: bool = True,
) -> CompanyInvitation:
    """Insert a new hashed CompanyInvitation row and flush without committing."""
    invitation = CompanyInvitation(
        company_id=company_id,
        code_hash=code_hash,
        label=label,
        created_by_user_id=created_by_user_id,
        max_uses=max_uses,
        expires_at=expires_at,
        is_active=is_active,
    )
    db.add(invitation)
    db.flush()
    return invitation
