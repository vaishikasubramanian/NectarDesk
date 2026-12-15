"""SQLAlchemy 2 model for ticket and comment attachment metadata."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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
    from app.models.ticket_comment import TicketComment
    from app.models.user import User


class TicketAttachment(Base):
    """Metadata for uploaded ticket/comment files stored under UPLOAD_DIR."""

    __tablename__ = "ticket_attachments"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ticket_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    comment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    uploaded_by_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(100), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    ticket: Mapped[Ticket] = relationship(
        "Ticket",
        back_populates="attachments",
        foreign_keys="[TicketAttachment.ticket_id]",
    )
    comment: Mapped[TicketComment | None] = relationship(
        "TicketComment",
        back_populates="attachments",
        primaryjoin="TicketAttachment.comment_id == TicketComment.id",
        foreign_keys="[TicketAttachment.comment_id]",
    )
    uploaded_by_user: Mapped[User] = relationship(
        "User",
        foreign_keys="[TicketAttachment.uploaded_by_user_id]",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["comment_id", "ticket_id"],
            ["ticket_comments.id", "ticket_comments.ticket_id"],
            name="fk_ticket_attachments_comment_ticket",
            ondelete="SET NULL (comment_id)",
        ),
        UniqueConstraint(
            "stored_filename",
            name="uq_ticket_attachments_stored_filename",
        ),
        CheckConstraint(
            "file_size_bytes > 0",
            name="chk_ticket_attachments_file_size_bytes",
        ),
    )
