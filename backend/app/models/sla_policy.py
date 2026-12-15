"""SQLAlchemy 2 model for configurable priority-based SLA policies."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.user import User


class SlaPolicy(Base):
    """Configurable first-response and resolution SLA targets per priority."""

    __tablename__ = "sla_policies"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    priority: Mapped[str] = mapped_column(String(20), nullable=False)
    first_response_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_by_user_id: Mapped[int | None] = mapped_column(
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

    updated_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[SlaPolicy.updated_by_user_id]",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="sla_policy",
        foreign_keys="[Ticket.sla_policy_id]",
    )

    __table_args__ = (
        UniqueConstraint("priority", name="uq_sla_policies_priority"),
        CheckConstraint(
            "priority IN ('Urgent', 'High', 'Medium', 'Low')",
            name="chk_sla_policies_priority",
        ),
        CheckConstraint(
            "first_response_minutes > 0",
            name="chk_sla_policies_first_response_minutes",
        ),
        CheckConstraint(
            "resolution_minutes > 0 AND resolution_minutes >= first_response_minutes",
            name="chk_sla_policies_resolution_minutes",
        ),
    )
