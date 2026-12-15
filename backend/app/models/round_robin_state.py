"""SQLAlchemy 2 model for singleton round-robin assignment rotation state."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.user import User


class RoundRobinState(Base):
    """Singleton row tracking the last Support Agent assigned by round-robin."""

    __tablename__ = "round_robin_state"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        server_default=text("1"),
        default=1,
    )
    last_assigned_agent_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    last_assigned_agent: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[RoundRobinState.last_assigned_agent_id]",
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="chk_round_robin_state_singleton"),
    )
