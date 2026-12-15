"""SQLAlchemy 2 model for in-app notifications."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.user import User


class Notification(Base):
    """In-app notification with read-state consistency and deduplication key."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    recipient_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    dedup_key: Mapped[str | None] = mapped_column(String(150), nullable=True)
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    recipient_user: Mapped[User] = relationship(
        "User",
        foreign_keys="[Notification.recipient_user_id]",
    )
    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="notifications",
        foreign_keys="[Notification.ticket_id]",
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('new_ticket', 'ticket_assigned', 'ticket_reply', "
            "'sla_first_response_breach', 'sla_resolution_breach')",
            name="chk_notifications_event_type",
        ),
        CheckConstraint(
            "(is_read = FALSE AND read_at IS NULL) OR (is_read = TRUE AND read_at IS NOT NULL)",
            name="chk_notifications_read_consistency",
        ),
        Index(
            "ix_notifications_recipient_read_created",
            "recipient_user_id",
            "is_read",
            created_at.desc(),
        ),
        Index(
            "uq_notifications_dedup_key",
            "dedup_key",
            unique=True,
            postgresql_where=text("dedup_key IS NOT NULL"),
        ),
    )
