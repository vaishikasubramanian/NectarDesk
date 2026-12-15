"""SQLAlchemy 2 model for ticket public comments and private internal notes."""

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
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.ticket import Ticket
    from app.models.ticket_attachment import TicketAttachment
    from app.models.user import User


class TicketComment(Base):
    """Chronological public comment or staff-only internal note on a ticket."""

    __tablename__ = "ticket_comments"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="comments",
        foreign_keys="[TicketComment.ticket_id]",
    )
    author: Mapped[User] = relationship(
        "User",
        foreign_keys="[TicketComment.author_id]",
    )
    attachments: Mapped[list[TicketAttachment]] = relationship(
        "TicketAttachment",
        back_populates="comment",
        primaryjoin="TicketComment.id == TicketAttachment.comment_id",
        foreign_keys="[TicketAttachment.comment_id]",
        cascade="save-update, merge",
        passive_deletes=True,
    )

    __table_args__ = (
        UniqueConstraint("id", "ticket_id", name="uq_ticket_comments_id_ticket"),
        CheckConstraint(
            "LENGTH(TRIM(body)) > 0",
            name="chk_ticket_comments_body_not_empty",
        ),
        Index(
            "ix_ticket_comments_ticket_internal_created",
            "ticket_id",
            "is_internal",
            created_at.asc(),
        ),
    )
