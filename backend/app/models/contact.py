"""SQLAlchemy 2 model for CRM contacts linked to companies and optional Customer users."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.company import Company
    from app.models.ticket import Ticket
    from app.models.user import User


class Contact(Base):
    """CRM contact person belonging to a company and optionally linked to a Customer user."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    job_title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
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

    company: Mapped[Company] = relationship(
        "Company",
        back_populates="contacts",
        foreign_keys="[Contact.company_id]",
    )
    user: Mapped[User | None] = relationship(
        "User",
        back_populates="contact",
        primaryjoin="Contact.user_id == User.id",
        foreign_keys="[Contact.user_id]",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="contact",
        primaryjoin="Contact.id == Ticket.contact_id",
        foreign_keys="[Ticket.contact_id]",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "company_id"],
            ["users.id", "users.company_id"],
            name="fk_contacts_user_company",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("user_id", name="uq_contacts_user_id"),
        UniqueConstraint("id", "company_id", name="uq_contacts_id_company"),
        Index(
            "uq_contacts_company_email_lower",
            "company_id",
            func.lower(email),
            unique=True,
        ),
        Index("ix_contacts_full_name_lower", func.lower(full_name)),
    )
