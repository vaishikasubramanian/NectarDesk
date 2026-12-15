"""Data-access queries for hashed CompanyInvitation records."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.models.company_invitation import CompanyInvitation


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
