"""Data-access queries for the singleton round_robin_state rotation table."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.round_robin_state import RoundRobinState


def get_state_for_update(db: Session) -> RoundRobinState:
    """Lock and return the singleton RoundRobinState row (id=1) via FOR UPDATE."""
    stmt = (
        select(RoundRobinState)
        .where(RoundRobinState.id == 1)
        .with_for_update()
    )
    state = db.scalar(stmt)
    if state is None:
        raise RuntimeError(
            "RoundRobinState singleton row (id=1) is missing; verify Alembic migrations."
        )
    return state


def update_last_assigned(
    db: Session,
    state: RoundRobinState,
    agent_id: int | None,
    *,
    updated_at: datetime,
) -> RoundRobinState:
    """Update the singleton pointer to last_assigned_agent_id and flush without committing."""
    state.last_assigned_agent_id = agent_id
    state.updated_at = updated_at
    db.flush()
    return state
