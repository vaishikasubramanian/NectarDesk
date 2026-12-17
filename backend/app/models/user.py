"""SQLAlchemy 2 model for authenticated system users across all four roles."""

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
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

if TYPE_CHECKING:
    from app.models.company import Company
    from app.models.contact import Contact


class User(Base):
    """System user account (Customer, Support Agent, Team Lead, or Admin)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=True,
    )
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    is_available_for_assignment: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=text("true"),
    )
    token_version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
        default=1,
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

    company: Mapped[Company | None] = relationship("Company", back_populates="users")
    contact: Mapped[Contact | None] = relationship(
        "Contact",
        back_populates="user",
        uselist=False,
        primaryjoin="User.id == Contact.user_id",
        foreign_keys="[Contact.user_id]",
    )

    __table_args__ = (
        UniqueConstraint("id", "company_id", name="uq_users_id_company"),
        CheckConstraint(
            "role IN ('Customer', 'Support Agent', 'Team Lead', 'Admin')",
            name="chk_users_role",
        ),
        CheckConstraint(
            "(role = 'Customer' AND company_id IS NOT NULL) "
            "OR (role <> 'Customer' AND company_id IS NULL)",
            name="chk_users_customer_company",
        ),
        CheckConstraint("token_version >= 1", name="chk_users_token_version"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
        Index(
            "ix_users_round_robin_pool",
            "role",
            "is_active",
            "is_available_for_assignment",
        ),
    )
