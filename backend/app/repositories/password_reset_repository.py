"""Data-access queries for hashed single-use PasswordResetToken records."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.password_reset_token import PasswordResetToken


def create(
    db: Session,
    *,
    user_id: int,
    token_hash: str,
    expires_at: datetime,
    created_at: datetime | None = None,
) -> PasswordResetToken:
    """Insert a PasswordResetToken row and flush without committing."""
    token_row = PasswordResetToken(
        user_id=user_id,
        token_hash=token_hash,
        expires_at=expires_at,
    )
    if created_at is not None:
        token_row.created_at = created_at
    db.add(token_row)
    db.flush()
    return token_row


def get_by_token_hash_for_update(
    db: Session,
    token_hash: str,
) -> PasswordResetToken | None:
    """Lock and return a PasswordResetToken matching token_hash with its User loaded."""
    stmt = (
        select(PasswordResetToken)
        .options(selectinload(PasswordResetToken.user))
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )
    return db.scalar(stmt)


def invalidate_open_tokens_for_user(
    db: Session,
    user_id: int,
    *,
    used_at: datetime,
    exclude_token_id: int | None = None,
) -> int:
    """Mark all unused password reset tokens for a user as consumed inside caller tx."""
    stmt = (
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user_id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=used_at)
        .execution_options(synchronize_session=False)
    )
    if exclude_token_id is not None:
        stmt = stmt.where(PasswordResetToken.id != exclude_token_id)

    result = db.execute(stmt)
    db.flush()
    return int(result.rowcount or 0)


def delete_expired_or_used_before(
    db: Session,
    *,
    cutoff: datetime,
    batch_size: int = 500,
) -> int:
    """Delete up to batch_size stale expired or consumed password reset tokens."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1.")

    stale_ids_stmt = (
        select(PasswordResetToken.id)
        .where(
            or_(
                PasswordResetToken.expires_at < cutoff,
                PasswordResetToken.used_at < cutoff,
            )
        )
        .order_by(PasswordResetToken.id.asc())
        .limit(batch_size)
    )
    stale_ids = list(db.scalars(stale_ids_stmt).all())
    if not stale_ids:
        return 0

    result = db.execute(
        delete(PasswordResetToken)
        .where(PasswordResetToken.id.in_(stale_ids))
        .execution_options(synchronize_session=False)
    )
    db.flush()
    return int(result.rowcount or 0)
