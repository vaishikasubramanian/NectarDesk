"""Pytest fixtures and strict disposable-database safety guards."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.config import get_settings
from app.core.database import create_db_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"
EXPECTED_TEST_DB_NAME = "nectardesk_test_db"
PROTECTED_DEV_DB_NAME = "nectardesk_db"


def validate_test_database_url() -> str:
    """Validate TEST_DATABASE_URL is configured and strictly isolated from development DB."""
    get_settings.cache_clear()
    settings = get_settings()

    raw_test_url = settings.TEST_DATABASE_URL
    if not raw_test_url or not raw_test_url.strip():
        raise RuntimeError(
            "TEST_DATABASE_URL must be configured before running automated tests."
        )

    raw_dev_url = settings.DATABASE_URL
    if raw_test_url.strip() == raw_dev_url.strip():
        raise RuntimeError(
            "Refusing to run tests: TEST_DATABASE_URL matches DATABASE_URL."
        )

    dev_url = make_url(raw_dev_url)
    test_url = make_url(raw_test_url)

    if not test_url.database or test_url.database == PROTECTED_DEV_DB_NAME:
        raise RuntimeError(
            f"Refusing to run tests against '{test_url.database}': "
            f"development database '{PROTECTED_DEV_DB_NAME}' is strictly protected."
        )

    if test_url.database != EXPECTED_TEST_DB_NAME:
        raise RuntimeError(
            f"Refusing to run tests against '{test_url.database}': "
            f"expected disposable test database '{EXPECTED_TEST_DB_NAME}'."
        )

    if (test_url.host, test_url.port, test_url.database) == (
        dev_url.host,
        dev_url.port,
        dev_url.database,
    ):
        raise RuntimeError(
            "Refusing to run tests: TEST_DATABASE_URL targets the same host/port/database as DATABASE_URL."
        )

    return raw_test_url


def make_test_alembic_config(test_database_url: str | None = None) -> Config:
    """Create an isolated Alembic Config strictly bound to TEST_DATABASE_URL."""
    validated_url = test_database_url or validate_test_database_url()
    alembic_cfg = Config(str(ALEMBIC_INI_PATH))
    alembic_cfg.attributes["require_explicit_url"] = True
    alembic_cfg.set_main_option("sqlalchemy.url", validated_url.replace("%", "%%"))
    return alembic_cfg


def pytest_configure(config: pytest.Config) -> None:
    """Run test database safety guard before Pytest collects or executes any DB operation."""
    try:
        validate_test_database_url()
    except RuntimeError as exc:
        pytest.exit(str(exc), returncode=2)


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Return validated TEST_DATABASE_URL targeting nectardesk_test_db."""
    return validate_test_database_url()


@pytest.fixture(scope="session")
def migrated_test_db(test_database_url: str) -> str:
    """Confirm live connection targets nectardesk_test_db and migrate to head once."""
    probe_engine = create_engine(test_database_url, poolclass=NullPool, future=True)
    try:
        with probe_engine.connect() as conn:
            current_db = conn.execute(text("SELECT current_database()")).scalar_one()
            if current_db != EXPECTED_TEST_DB_NAME:
                raise RuntimeError(
                    f"Connected to '{current_db}', expected '{EXPECTED_TEST_DB_NAME}'."
                )
    finally:
        probe_engine.dispose()

    alembic_cfg = make_test_alembic_config(test_database_url)
    command.upgrade(alembic_cfg, "head")
    return test_database_url


@pytest.fixture(scope="session")
def test_engine(migrated_test_db: str) -> Generator[Engine, None, None]:
    """Provide a SQLAlchemy engine bound exclusively to TEST_DATABASE_URL."""
    engine = create_db_engine(migrated_test_db)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db_session(test_engine: Engine) -> Generator[Session, None, None]:
    """Provide a savepoint-isolated Session rolled back cleanly after every test."""
    connection = test_engine.connect()
    outer_transaction = connection.begin()
    session = Session(
        bind=connection,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()
