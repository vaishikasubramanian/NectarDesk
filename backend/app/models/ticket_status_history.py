"""SQLAlchemy 2 model for ticket status transition history."""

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
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.user import User


class TicketStatusHistory(Base):
    """Chronological record of every ticket lifecycle status change."""

    __tablename__ = "ticket_status_history"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    changed_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    change_source: Mapped[str] = mapped_column(String(40), nullable=False)
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="status_history",
        foreign_keys="[TicketStatusHistory.ticket_id]",
    )
    changed_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[TicketStatusHistory.changed_by_user_id]",
    )

    __table_args__ = (
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('New', 'Open', 'In Progress', 'Waiting on Customer', 'Resolved', 'Closed')",
            name="chk_ticket_status_history_from_status",
        ),
        CheckConstraint(
            "to_status IN ('New', 'Open', 'In Progress', 'Waiting on Customer', 'Resolved', 'Closed')",
            name="chk_ticket_status_history_to_status",
        ),
        CheckConstraint(
            "change_source IN ('user', 'system_auto_assign', 'system_customer_reply', 'system_auto_close')",
            name="chk_ticket_status_history_change_source",
        ),
        Index(
            "ix_ticket_status_history_ticket_created",
            "ticket_id",
            created_at.asc(),
        ),
    )
