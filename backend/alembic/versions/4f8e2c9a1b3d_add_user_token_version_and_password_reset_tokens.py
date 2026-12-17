"""add_user_token_version_and_password_reset_tokens

Revision ID: 4f8e2c9a1b3d
Revises: 209f4173b67c
Create Date: 2026-12-16 16:08:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4f8e2c9a1b3d'
down_revision: Union[str, Sequence[str], None] = '209f4173b67c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add User.token_version and password_reset_tokens table."""
    op.add_column(
        'users',
        sa.Column(
            'token_version',
            sa.Integer(),
            server_default=sa.text('1'),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f('chk_users_token_version'),
        'users',
        'token_version >= 1',
    )

    op.create_table(
        'password_reset_tokens',
        sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column('user_id', sa.BigInteger(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            'expires_at > created_at',
            name=op.f('chk_password_reset_tokens_expiry'),
        ),
        sa.ForeignKeyConstraint(
            ['user_id'],
            ['users.id'],
            name=op.f('fk_password_reset_tokens_user_id_users'),
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_password_reset_tokens')),
    )
    op.create_index(
        'uq_password_reset_tokens_token_hash',
        'password_reset_tokens',
        ['token_hash'],
        unique=True,
    )
    op.create_index(
        'ix_password_reset_tokens_user_open',
        'password_reset_tokens',
        ['user_id', 'used_at'],
        unique=False,
    )
    op.create_index(
        'ix_password_reset_tokens_expires_at',
        'password_reset_tokens',
        ['expires_at'],
        unique=False,
    )


def downgrade() -> None:
    """Remove password_reset_tokens table and User.token_version column."""
    op.drop_index('ix_password_reset_tokens_expires_at', table_name='password_reset_tokens')
    op.drop_index('ix_password_reset_tokens_user_open', table_name='password_reset_tokens')
    op.drop_index('uq_password_reset_tokens_token_hash', table_name='password_reset_tokens')
    op.drop_table('password_reset_tokens')

    op.drop_constraint(op.f('chk_users_token_version'), 'users', type_='check')
    op.drop_column('users', 'token_version')
