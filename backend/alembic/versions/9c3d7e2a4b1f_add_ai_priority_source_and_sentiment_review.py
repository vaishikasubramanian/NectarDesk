"""add_ai_priority_source_and_sentiment_review

Revision ID: 9c3d7e2a4b1f
Revises: 4f8e2c9a1b3d
Create Date: 2026-12-16 23:58:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9c3d7e2a4b1f"
down_revision: Union[str, Sequence[str], None] = "4f8e2c9a1b3d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add independent priority AI source and sentiment review preparation columns."""
    op.add_column(
        "tickets",
        sa.Column(
            "ai_priority_classification_source",
            sa.String(length=30),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        op.f("chk_tickets_ai_priority_classification_source"),
        "tickets",
        "ai_priority_classification_source IS NULL "
        "OR ai_priority_classification_source IN ('ml_model', 'fallback_rules')",
    )
    op.add_column(
        "tickets",
        sa.Column(
            "ai_sentiment_reviewed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "tickets",
        sa.Column(
            "ai_sentiment_overridden",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Remove priority AI source and sentiment review preparation columns."""
    op.drop_column("tickets", "ai_sentiment_overridden")
    op.drop_column("tickets", "ai_sentiment_reviewed")
    op.drop_constraint(
        op.f("chk_tickets_ai_priority_classification_source"),
        "tickets",
        type_="check",
    )
    op.drop_column("tickets", "ai_priority_classification_source")
