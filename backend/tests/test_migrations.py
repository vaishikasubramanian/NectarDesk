"""Tests for database safety guards, connectivity, Alembic round-trips, and singleton init."""

from __future__ import annotations

from types import SimpleNamespace

from alembic import command
import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.core.database import check_database_connection, create_db_engine
from app.models import RoundRobinState
import tests.conftest as test_conftest


def test_safety_guard_rejects_unsafe_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure TEST_DATABASE_URL validation refuses missing, dev, or mismatched DB URLs."""
    dev_url = "postgresql+psycopg://user:pass@localhost:5432/nectardesk_db"

    def _fake_settings(test_url: str | None) -> SimpleNamespace:
        return SimpleNamespace(DATABASE_URL=dev_url, TEST_DATABASE_URL=test_url)

    for bad_url in (
        None,
        "",
        "   ",
        dev_url,
        "postgresql+psycopg://user:other@localhost:5432/nectardesk_db",
        "postgresql+psycopg://user:pass@localhost:5432/other_db",
    ):
        def _loader(u=bad_url):
            return _fake_settings(u)

        _loader.cache_clear = lambda: None  # type: ignore[attr-defined]
        monkeypatch.setattr(test_conftest, "get_settings", _loader)

        with pytest.raises(RuntimeError):
            test_conftest.validate_test_database_url()


def test_database_connectivity(test_engine: Engine) -> None:
    """Verify check_database_connection succeeds on test DB and fails safely on invalid port."""
    assert check_database_connection(test_engine) is True
    with test_engine.connect() as conn:
        assert conn.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"

    unreachable = create_db_engine(
        "postgresql+psycopg://u:secretpass@127.0.0.1:5999/nectardesk_test_db"
    )
    try:
        assert check_database_connection(unreachable) is False
    finally:
        unreachable.dispose()


def test_migration_upgrade_downgrade_upgrade_round_trip(
    test_database_url: str,
    test_engine: Engine,
) -> None:
    """Verify full Alembic upgrade -> downgrade -> upgrade round-trip on nectardesk_test_db."""
    # Dispose pooled connections so no open transactions/connections interfere with DDL locks
    test_engine.dispose()

    alembic_cfg = test_conftest.make_test_alembic_config(test_database_url)
    inspect_engine = create_engine(test_database_url, poolclass=NullPool, future=True)

    expected_tables = [
        "companies",
        "company_invitations",
        "contacts",
        "notifications",
        "round_robin_state",
        "sla_policies",
        "ticket_assignments",
        "ticket_attachments",
        "ticket_comments",
        "ticket_sla_pauses",
        "ticket_status_history",
        "tickets",
        "users",
    ]

    try:
        # 1. Downgrade to base and verify all 13 app tables are removed
        command.downgrade(alembic_cfg, "base")
        with inspect_engine.connect() as conn:
            remaining = conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name <> 'alembic_version' "
                    "ORDER BY table_name"
                )
            ).scalars().all()
            assert remaining == []

        # 2. Upgrade to head and verify all 13 tables, revision, and singleton row
        command.upgrade(alembic_cfg, "head")
        with inspect_engine.connect() as conn:
            tables = conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name <> 'alembic_version' "
                    "ORDER BY table_name"
                )
            ).scalars().all()
            assert tables == expected_tables

            rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert rev == "a6103de016a6"

            rr_rows = conn.execute(
                text("SELECT id, last_assigned_agent_id FROM round_robin_state")
            ).fetchall()
            assert [(r[0], r[1]) for r in rr_rows] == [(1, None)]

        # 3. Second downgrade -> upgrade round-trip confirms full idempotency
        command.downgrade(alembic_cfg, "base")
        command.upgrade(alembic_cfg, "head")
    finally:
        inspect_engine.dispose()


def test_round_robin_state_singleton_constraint(db_session: Session) -> None:
    """Confirm round_robin_state has singleton row id=1 and rejects id != 1."""
    singleton = db_session.get(RoundRobinState, 1)
    assert singleton is not None
    assert singleton.last_assigned_agent_id is None

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(RoundRobinState(id=2))
            db_session.flush()
