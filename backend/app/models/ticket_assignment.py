"""SQLAlchemy 2 model for ticket assignment and reassignment history."""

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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.user import User


class TicketAssignment(Base):
    """Records round-robin and manual ticket assignments with active interval tracking."""

    __tablename__ = "ticket_assignments"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_to_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    assignment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="assignments",
        foreign_keys="[TicketAssignment.ticket_id]",
    )
    assigned_to_user: Mapped[User] = relationship(
        "User",
        foreign_keys="[TicketAssignment.assigned_to_id]",
    )
    assigned_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[TicketAssignment.assigned_by_user_id]",
    )

    __table_args__ = (
        CheckConstraint(
            "assignment_type IN ('round_robin', 'manual')",
            name="chk_ticket_assignments_assignment_type",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= assigned_at",
            name="chk_assignment_time_order",
        ),
        Index(
            "uq_ticket_active_assignment",
            "ticket_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
    )
