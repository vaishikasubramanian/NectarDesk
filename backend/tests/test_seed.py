"""Tests for the idempotent NectarDesk demo seed script (savepoint-isolated)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import verify_invitation_code, verify_password
from app.models import (
    Company,
    CompanyInvitation,
    Contact,
    Notification,
    SlaPolicy,
    Ticket,
    TicketAssignment,
    TicketComment,
    TicketSlaPause,
    TicketStatus,
    TicketStatusHistory,
    User,
    UserRole,
)
from app.repositories import sla_policy_repository, user_repository
from app.services import ticket_service
from scripts import seed as seed_module


def test_seed_demo_data_populates_all_roles_statuses_and_is_idempotent(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seeding creates expected demo entities once and repeats with zero duplicates."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        TEST_DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        SECRET_KEY="phase1-seed-test-jwt-secret-key-at-least-48-1",
        INVITATION_PEPPER="phase1-seed-test-pepper-secret-at-least-48-1",
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)

    fixed_now = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    first = seed_module.seed_demo_data(db_session, now=fixed_now)

    assert first.companies_created == 2
    assert first.companies_existing == 0
    assert first.users_created == 6
    assert first.users_existing == 0
    assert first.contacts_created == 3
    assert first.contacts_existing == 0
    assert first.invitations_created == 2
    assert first.invitations_existing == 0
    assert first.tickets_created == 8
    assert first.tickets_existing == 0
    assert first.notifications_created == 9

    roles = set(db_session.scalars(select(User.role)).all())
    assert roles == {
        UserRole.ADMIN.value,
        UserRole.TEAM_LEAD.value,
        UserRole.SUPPORT_AGENT.value,
        UserRole.CUSTOMER.value,
    }

    statuses = set(db_session.scalars(select(Ticket.status)).all())
    assert statuses == {
        TicketStatus.NEW.value,
        TicketStatus.OPEN.value,
        TicketStatus.IN_PROGRESS.value,
        TicketStatus.WAITING_ON_CUSTOMER.value,
        TicketStatus.RESOLVED.value,
        TicketStatus.CLOSED.value,
    }

    customer = user_repository.get_by_email_ci(db_session, "customer.acme@nectardesk.demo")
    assert customer is not None
    assert verify_password(seed_module.DEFAULT_DEMO_PASSWORD, customer.password_hash)

    invitations = list(db_session.scalars(select(CompanyInvitation)).all())
    assert len(invitations) == 2
    assert any(verify_invitation_code("ACME-DEMO-2026", inv.code_hash) for inv in invitations)
    assert any(verify_invitation_code("BEACON-DEMO-2026", inv.code_hash) for inv in invitations)

    assert db_session.scalar(select(func.count(TicketComment.id))) == 7
    assert db_session.scalar(select(func.count(TicketSlaPause.id))) == 2
    assert db_session.scalar(select(func.count(TicketAssignment.id))) == 7
    assert db_session.scalar(select(func.count(TicketStatusHistory.id))) >= 8
    assert db_session.scalar(select(func.count(Notification.id))) == 9

    # Repeat execution must not duplicate or mutate anything.
    second = seed_module.seed_demo_data(db_session, now=fixed_now)
    assert second.companies_created == 0
    assert second.companies_existing == 2
    assert second.users_created == 0
    assert second.users_existing == 6
    assert second.contacts_created == 0
    assert second.contacts_existing == 3
    assert second.invitations_created == 0
    assert second.invitations_existing == 2
    assert second.tickets_created == 0
    assert second.tickets_existing == 8
    assert second.notifications_created == 0

    assert db_session.scalar(select(func.count(Company.id))) == 2
    assert db_session.scalar(select(func.count(User.id))) == 6
    assert db_session.scalar(select(func.count(Contact.id))) == 3
    assert db_session.scalar(select(func.count(CompanyInvitation.id))) == 2
    assert db_session.scalar(select(func.count(Ticket.id))) == 8
    assert db_session.scalar(select(func.count(Notification.id))) == 9


def test_seed_preserves_existing_users_passwords_and_sla_policies(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seeding must never overwrite existing user passwords, roles, or Admin SLA edits."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        TEST_DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        SECRET_KEY="phase1-seed-test-jwt-secret-key-at-least-48-2",
        INVITATION_PEPPER="phase1-seed-test-pepper-secret-at-least-48-2",
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)

    # Pre-create admin with custom password and edit Urgent SLA policy.
    existing_admin = user_repository.create(
        db_session,
        company_id=None,
        full_name="Existing Local Admin",
        email="admin@nectardesk.demo",
        password_hash="custom-existing-argon2-hash-preserved",
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    urgent_policy = sla_policy_repository.get_by_priority(db_session, "Urgent")
    assert urgent_policy is not None
    urgent_policy.first_response_minutes = 45
    urgent_policy.resolution_minutes = 180
    db_session.flush()

    summary = seed_module.seed_demo_data(db_session)
    assert summary.users_existing == 1
    assert summary.users_created == 5

    db_session.refresh(existing_admin)
    assert existing_admin.password_hash == "custom-existing-argon2-hash-preserved"
    assert existing_admin.full_name == "Existing Local Admin"

    refreshed_policy = db_session.scalar(
        select(SlaPolicy).where(SlaPolicy.priority == "Urgent")
    )
    assert refreshed_policy is not None
    assert refreshed_policy.first_response_minutes == 45
    assert refreshed_policy.resolution_minutes == 180


def test_run_seed_refuses_production_environment(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """CLI entrypoint must refuse execution when APP_ENV=production."""
    prod_cfg = Settings(
        _env_file=None,
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        TEST_DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        SECRET_KEY="phase1-seed-test-jwt-secret-key-at-least-48-3",
        INVITATION_PEPPER="phase1-seed-test-pepper-secret-at-least-48-3",
    )
    monkeypatch.setattr(seed_module, "get_settings", lambda: prod_cfg)

    def _should_not_open_session() -> Session:
        raise AssertionError("SessionLocal should not be called in production.")

    monkeypatch.setattr(seed_module, "SessionLocal", _should_not_open_session)

    exit_code = seed_module.run_seed()
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "production" in captured.err.lower()


@pytest.mark.parametrize("bad_password", ["short", "        ", "x" * 129])
def test_resolve_demo_password_rejects_invalid_values(bad_password: str) -> None:
    """SEED_DEMO_PASSWORD validator rejects short, blank, or oversized values."""
    with pytest.raises(ValueError, match="SEED_DEMO_PASSWORD"):
        seed_module.resolve_demo_password(bad_password)


def test_seeded_resolved_tickets_power_ai_reply_suggestions(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seeded historical resolutions should match similar same-company tickets via TF-IDF."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        TEST_DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db",
        SECRET_KEY="phase1-seed-test-jwt-secret-key-at-least-48-4",
        INVITATION_PEPPER="phase1-seed-test-pepper-secret-at-least-48-4",
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)

    fixed_now = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
    seed_module.seed_demo_data(db_session, now=fixed_now)

    acme = db_session.scalar(select(Company).where(Company.name == "Acme Cloud Corp"))
    contact = db_session.scalar(
        select(Contact).where(Contact.email == "customer.acme@nectardesk.demo")
    )
    customer = user_repository.get_by_email_ci(db_session, "customer.acme@nectardesk.demo")
    agent1 = user_repository.get_by_email_ci(db_session, "agent1@nectardesk.demo")
    assert acme is not None and contact is not None and customer is not None and agent1 is not None

    probe_ticket = Ticket(
        company_id=acme.id,
        contact_id=contact.id,
        created_by_user_id=customer.id,
        assigned_to_id=agent1.id,
        title="Webhook TLS handshake timeout on outbound deliveries",
        description="Our webhook receiver sees TLS handshake timeouts when events are sent.",
        category="Technical",
        priority="Medium",
        status=TicketStatus.OPEN.value,
        version=1,
        sla_started_at=fixed_now,
        first_response_target_minutes=480,
        resolution_target_minutes=2880,
        first_response_due_at=fixed_now,
        resolution_due_at=fixed_now,
    )
    db_session.add(probe_ticket)
    db_session.flush()

    suggestion = ticket_service.get_ticket_ai_reply_suggestion(
        db_session,
        probe_ticket.id,
        acting_user=agent1,
    )
    assert suggestion.source == "tfidf_similarity"
    assert len(suggestion.similar_tickets) >= 1
    assert "TLS" in suggestion.draft_body
