"""SQLAlchemy 2 model for hashed company registration invitation codes."""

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
    from app.models.user import User


class CompanyInvitation(Base):
    """Hashed invitation code bound to an existing company for Customer registration."""

    __tablename__ = "company_invitations"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False,
    )
    code_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_by_user_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    used_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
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

    company: Mapped[Company] = relationship(
        "Company",
        back_populates="invitations",
        foreign_keys="[CompanyInvitation.company_id]",
    )
    created_by_user: Mapped[User | None] = relationship(
        "User",
        foreign_keys="[CompanyInvitation.created_by_user_id]",
    )

    __table_args__ = (
        UniqueConstraint("code_hash", name="uq_company_invitations_code_hash"),
        CheckConstraint(
            "max_uses IS NULL OR max_uses > 0",
            name="chk_company_invitations_max_uses",
        ),
        CheckConstraint(
            "used_count >= 0",
            name="chk_company_invitations_used_count",
        ),
        CheckConstraint(
            "max_uses IS NULL OR used_count <= max_uses",
            name="chk_invitation_usage",
        ),
        Index(
            "ix_company_invitations_company_active",
            "company_id",
            "is_active",
        ),
    )
