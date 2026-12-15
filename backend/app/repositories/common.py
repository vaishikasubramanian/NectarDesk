"""Shared SQLAlchemy 2 query helpers for search escaping and pagination."""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def escape_like_term(term: str) -> str:
    """Escape LIKE/ILIKE wildcard characters and wrap in %...% for substring matching."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def paginate_select(
    db: Session,
    stmt: Select[tuple[T]],
    *,
    limit: int,
    offset: int,
) -> tuple[list[T], int]:
    """Execute a paginated SQLAlchemy 2 select query and return (items, total_count)."""
    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = int(db.scalar(count_stmt) or 0)
    items = list(db.scalars(stmt.limit(limit).offset(offset)).all())
    return items, total
