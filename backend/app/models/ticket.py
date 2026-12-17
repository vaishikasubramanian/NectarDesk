"""SQLAlchemy 2 model for the central support ticket entity."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.company import Company
    from app.models.contact import Contact
    from app.models.notification import Notification
    from app.models.sla_policy import SlaPolicy
    from app.models.ticket_assignment import TicketAssignment
    from app.models.ticket_attachment import TicketAttachment
    from app.models.ticket_comment import TicketComment
    from app.models.ticket_sla_pause import TicketSlaPause
    from app.models.ticket_status_history import TicketStatusHistory
    from app.models.user import User


class Ticket(Base):
    """Support ticket with lifecycle, concurrency version, SLA state, and AI fields."""

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    contact_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assigned_to_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    sla_policy_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("sla_policies.id", ondelete="SET NULL"),
        nullable=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    priority: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        server_default=text("'New'"),
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )

    # SLA tracking columns
    sla_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    first_response_target_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution_target_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    first_response_due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    resolution_due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    sla_paused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    waiting_paused_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    resolved_paused_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    first_responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    first_response_breached_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    resolution_breached_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    first_response_breach_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    resolution_breach_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    escalated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Lifecycle timestamps
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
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

    # AI prediction & agent review columns
    ai_predicted_category: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ai_predicted_priority: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ai_category_confidence: Mapped[float | None] = mapped_column(Double, nullable=True)
    ai_priority_confidence: Mapped[float | None] = mapped_column(Double, nullable=True)
    ai_classification_source: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ai_priority_classification_source: Mapped[str | None] = mapped_column(
        String(30), nullable=True
    )
    ai_sentiment_label: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ai_sentiment_score: Mapped[float | None] = mapped_column(Double, nullable=True)
    is_urgent_or_angry: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_category_reviewed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_priority_reviewed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_category_overridden: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_priority_overridden: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_sentiment_reviewed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )
    ai_sentiment_overridden: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("false"),
    )

    # Relationships
    company: Mapped[Company] = relationship(
        "Company",
        back_populates="tickets",
        foreign_keys="[Ticket.company_id]",
    )
    contact: Mapped[Contact] = relationship(
        "Contact",
        back_populates="tickets",
        primaryjoin="Ticket.contact_id == Contact.id",
        foreign_keys="[Ticket.contact_id]",
    )
    created_by_user: Mapped[User] = relationship(
        "User",
        foreign_keys="[Ticket.created_by_user_id]",
    )
    assigned_to_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[Ticket.assigned_to_id]",
    )
    sla_policy: Mapped[SlaPolicy | None] = relationship(
        "SlaPolicy",
        back_populates="tickets",
        foreign_keys="[Ticket.sla_policy_id]",
    )
    sla_pauses: Mapped[list[TicketSlaPause]] = relationship(
        "TicketSlaPause",
        back_populates="ticket",
        foreign_keys="[TicketSlaPause.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    comments: Mapped[list[TicketComment]] = relationship(
        "TicketComment",
        back_populates="ticket",
        foreign_keys="[TicketComment.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    attachments: Mapped[list[TicketAttachment]] = relationship(
        "TicketAttachment",
        back_populates="ticket",
        foreign_keys="[TicketAttachment.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    status_history: Mapped[list[TicketStatusHistory]] = relationship(
        "TicketStatusHistory",
        back_populates="ticket",
        foreign_keys="[TicketStatusHistory.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    assignments: Mapped[list[TicketAssignment]] = relationship(
        "TicketAssignment",
        back_populates="ticket",
        foreign_keys="[TicketAssignment.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    notifications: Mapped[list[Notification]] = relationship(
        "Notification",
        back_populates="ticket",
        foreign_keys="[Notification.ticket_id]",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["contact_id", "company_id"],
            ["contacts.id", "contacts.company_id"],
            name="fk_tickets_contact_company",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "LENGTH(TRIM(title)) > 0",
            name="chk_tickets_title_not_empty",
        ),
        CheckConstraint(
            "LENGTH(TRIM(description)) > 0",
            name="chk_tickets_description_not_empty",
        ),
        CheckConstraint(
            "category IN ('Technical', 'Billing', 'Account', 'Bug', 'Feature Request', 'General')",
            name="chk_tickets_category",
        ),
        CheckConstraint(
            "priority IN ('Urgent', 'High', 'Medium', 'Low')",
            name="chk_tickets_priority",
        ),
        CheckConstraint(
            "status IN ('New', 'Open', 'In Progress', 'Waiting on Customer', 'Resolved', 'Closed')",
            name="chk_tickets_status",
        ),
        CheckConstraint("version >= 1", name="chk_tickets_version"),
        CheckConstraint(
            "first_response_target_minutes > 0",
            name="chk_tickets_first_response_target_minutes",
        ),
        CheckConstraint(
            "resolution_target_minutes > 0",
            name="chk_tickets_resolution_target_minutes",
        ),
        CheckConstraint(
            "waiting_paused_seconds >= 0",
            name="chk_tickets_waiting_paused_seconds",
        ),
        CheckConstraint(
            "resolved_paused_seconds >= 0",
            name="chk_tickets_resolved_paused_seconds",
        ),
        CheckConstraint(
            "ai_predicted_category IS NULL OR ai_predicted_category IN ('Technical', 'Billing', 'Account', 'Bug', 'Feature Request', 'General')",
            name="chk_tickets_ai_predicted_category",
        ),
        CheckConstraint(
            "ai_predicted_priority IS NULL OR ai_predicted_priority IN ('Urgent', 'High', 'Medium', 'Low')",
            name="chk_tickets_ai_predicted_priority",
        ),
        CheckConstraint(
            "ai_category_confidence IS NULL OR (ai_category_confidence >= 0.0 AND ai_category_confidence <= 1.0)",
            name="chk_tickets_ai_category_confidence",
        ),
        CheckConstraint(
            "ai_priority_confidence IS NULL OR (ai_priority_confidence >= 0.0 AND ai_priority_confidence <= 1.0)",
            name="chk_tickets_ai_priority_confidence",
        ),
        CheckConstraint(
            "ai_classification_source IS NULL OR ai_classification_source IN ('ml_model', 'fallback_rules')",
            name="chk_tickets_ai_classification_source",
        ),
        CheckConstraint(
            "ai_priority_classification_source IS NULL OR ai_priority_classification_source IN ('ml_model', 'fallback_rules')",
            name="chk_tickets_ai_priority_classification_source",
        ),
        CheckConstraint(
            "ai_sentiment_label IS NULL OR ai_sentiment_label IN ('Positive', 'Neutral', 'Negative', 'Angry')",
            name="chk_tickets_ai_sentiment_label",
        ),
        CheckConstraint(
            "(status = 'Waiting on Customer' AND sla_paused_at IS NOT NULL) "
            "OR (status <> 'Waiting on Customer' AND sla_paused_at IS NULL)",
            name="chk_tickets_pause_status",
        ),
        CheckConstraint(
            "(status = 'Resolved' AND resolved_at IS NOT NULL AND closed_at IS NULL) "
            "OR (status = 'Closed' AND resolved_at IS NOT NULL AND closed_at IS NOT NULL) "
            "OR (status NOT IN ('Resolved', 'Closed') AND resolved_at IS NULL AND closed_at IS NULL)",
            name="chk_tickets_lifecycle_timestamps",
        ),
        Index(
            "ix_tickets_company_status_created",
            "company_id",
            "status",
            created_at.desc(),
        ),
        Index(
            "ix_tickets_assigned_status_priority",
            "assigned_to_id",
            "status",
            "priority",
        ),
        Index(
            "ix_tickets_contact_created",
            "contact_id",
            created_at.desc(),
        ),
        Index(
            "ix_tickets_open_fr_sla",
            "first_response_due_at",
            postgresql_where=text(
                "status NOT IN ('Resolved', 'Closed') AND sla_paused_at IS NULL"
            ),
        ),
        Index(
            "ix_tickets_open_res_sla",
            "resolution_due_at",
            postgresql_where=text(
                "status NOT IN ('Resolved', 'Closed') AND sla_paused_at IS NULL"
            ),
        ),
        Index(
            "ix_tickets_resolved_auto_close",
            "resolved_at",
            postgresql_where=text("status = 'Resolved'"),
        ),
    )
