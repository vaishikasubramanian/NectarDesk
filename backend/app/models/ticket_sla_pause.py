"""SQLAlchemy 2 model for ticket SLA pause intervals in Waiting on Customer."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.user import User


class TicketSlaPause(Base):
    """Tracks individual Waiting-on-Customer SLA pause and resume intervals."""

    __tablename__ = "ticket_sla_pauses"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    paused_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    resumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paused_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resumed_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="sla_pauses",
        foreign_keys="[TicketSlaPause.ticket_id]",
    )
    paused_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[TicketSlaPause.paused_by_user_id]",
    )
    resumed_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[TicketSlaPause.resumed_by_user_id]",
    )

    __table_args__ = (
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0",
            name="chk_ticket_sla_pauses_duration_seconds",
        ),
        CheckConstraint(
            "(resumed_at IS NULL AND duration_seconds IS NULL) "
            "OR (resumed_at IS NOT NULL AND resumed_at >= paused_at AND duration_seconds IS NOT NULL)",
            name="chk_sla_pause_order",
        ),
        Index(
            "uq_ticket_active_sla_pause",
            "ticket_id",
            unique=True,
            postgresql_where=text("resumed_at IS NULL"),
        ),
    )
