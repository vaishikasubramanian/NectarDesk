"""SQLAlchemy 2 model for customer companies."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, Identity, Index, String, Text, DateTime, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.company_invitation import CompanyInvitation
    from app.models.contact import Contact
    from app.models.ticket import Ticket
    from app.models.user import User


class Company(Base):
    """Client organization owning users, contacts, invitations, and tickets."""

    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(150), nullable=True)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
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

    users: Mapped[list[User]] = relationship("User", back_populates="company")
    contacts: Mapped[list[Contact]] = relationship("Contact", back_populates="company")
    invitations: Mapped[list[CompanyInvitation]] = relationship(
        "CompanyInvitation",
        back_populates="company",
    )
    tickets: Mapped[list[Ticket]] = relationship(
        "Ticket",
        back_populates="company",
        foreign_keys="[Ticket.company_id]",
    )

    __table_args__ = (
        Index("uq_companies_name_lower", func.lower(name), unique=True),
    )
