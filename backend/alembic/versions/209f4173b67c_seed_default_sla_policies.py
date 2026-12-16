"""seed_default_sla_policies

Revision ID: 209f4173b67c
Revises: a6103de016a6
Create Date: 2026-12-16 01:22:45.686215

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '209f4173b67c'
down_revision: Union[str, Sequence[str], None] = 'a6103de016a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Seed the four default priority SLA policies idempotently."""
    op.execute(
        """
        INSERT INTO sla_policies (priority, first_response_minutes, resolution_minutes)
        VALUES
            ('Urgent', 60, 240),
            ('High', 240, 1440),
            ('Medium', 480, 2880),
            ('Low', 1440, 4320)
        ON CONFLICT (priority) DO NOTHING;
        """
    )


def downgrade() -> None:
    """Retain SLA policies safely without deleting pre-existing or customized rows."""
    # Intentionally non-destructive: deleting by priority on downgrade could remove
    # policies that existed prior to this revision or were customized afterwards.
    pass
