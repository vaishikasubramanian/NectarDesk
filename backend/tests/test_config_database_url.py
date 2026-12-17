"""Tests for safe DATABASE_URL assembly from discrete PostgreSQL settings."""

from __future__ import annotations

from alembic.config import Config
from pydantic import ValidationError
import pytest
from sqlalchemy.engine import make_url

from app.core.config import Settings


@pytest.mark.parametrize(
    "raw_password",
    [
        "p@ss#1:2/3%4$5",
        "leading@colon:slash/percent%hash#dollar$end",
        "simpleStrongPass99",
    ],
)
def test_settings_builds_database_url_safely_with_special_password_characters(
    raw_password: str,
) -> None:
    """Discrete POSTGRES_* fields encode @, #, :, /, %, and $ safely via URL.create."""
    cfg = Settings(
        _env_file=None,
        # Even if host .env has localhost DATABASE_URL, POSTGRES_HOST=db takes precedence.
        DATABASE_URL="postgresql+psycopg://old:old@localhost:5432/old_db",
        POSTGRES_HOST="db",
        POSTGRES_PORT=5432,
        POSTGRES_USER="nectardesk_user",
        POSTGRES_PASSWORD=raw_password,
        POSTGRES_DB="nectardesk_db",
    )

    assert cfg.DATABASE_URL is not None
    parsed = make_url(cfg.DATABASE_URL)
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.username == "nectardesk_user"
    assert parsed.password == raw_password
    assert parsed.host == "db"
    assert parsed.port == 5432
    assert parsed.database == "nectardesk_db"

    # Verify Alembic ConfigParser percent-escaping preserves the encoded password cleanly.
    alembic_cfg = Config()
    alembic_cfg.set_main_option("sqlalchemy.url", cfg.DATABASE_URL.replace("%", "%%"))
    recovered = alembic_cfg.get_main_option("sqlalchemy.url")
    assert recovered == cfg.DATABASE_URL
    assert make_url(recovered).password == raw_password


def test_settings_uses_direct_database_url_when_postgres_host_unset() -> None:
    """Local non-Docker configurations keep using explicit DATABASE_URL unchanged."""
    direct_url = "postgresql+psycopg://local_u:local_p@localhost:5432/nectardesk_db"
    cfg = Settings(_env_file=None, DATABASE_URL=direct_url)
    assert cfg.DATABASE_URL == direct_url


def test_settings_requires_non_empty_postgres_password_without_leaking_secret() -> None:
    """Missing POSTGRES_PASSWORD when POSTGRES_HOST is set fails cleanly."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            POSTGRES_HOST="db",
            POSTGRES_USER="nectardesk_user",
            POSTGRES_PASSWORD="",
            POSTGRES_DB="nectardesk_db",
        )
    assert "POSTGRES_PASSWORD" in str(exc_info.value)


def test_settings_rejects_boolean_or_out_of_range_postgres_port() -> None:
    """POSTGRES_PORT enforces strict non-boolean 1..65535 integer bounds."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            POSTGRES_HOST="db",
            POSTGRES_PORT=True,
            POSTGRES_USER="nectardesk_user",
            POSTGRES_PASSWORD="ValidPassword123",
            POSTGRES_DB="nectardesk_db",
        )
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            POSTGRES_HOST="db",
            POSTGRES_PORT=70000,
            POSTGRES_USER="nectardesk_user",
            POSTGRES_PASSWORD="ValidPassword123",
            POSTGRES_DB="nectardesk_db",
        )
