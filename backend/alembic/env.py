"""Alembic migration environment configured for NectarDesk."""

from __future__ import annotations

from logging.config import fileConfig
from pathlib import Path
import sys

from alembic import context
from sqlalchemy import engine_from_config, pool

# Ensure backend/ is importable regardless of current working directory
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
import app.models  # noqa: F401, E402  -- register all 13 SQLAlchemy models on Base.metadata
from app.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _configure_database_url() -> str:
    """Preserve an explicit Alembic URL (e.g. tests) or load DATABASE_URL for CLI use."""
    explicit_url = config.get_main_option("sqlalchemy.url")
    if explicit_url and explicit_url.strip():
        return explicit_url

    if config.attributes.get("require_explicit_url"):
        raise RuntimeError(
            "Explicit sqlalchemy.url is required for programmatic test migrations; "
            "refusing to fall back to DATABASE_URL."
        )

    database_url = get_settings().DATABASE_URL
    # Escape '%' for configparser interpolation used by Alembic config options
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (SQL script output only)."""
    url = _configure_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode using a NullPool SQLAlchemy engine."""
    _configure_database_url()
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
