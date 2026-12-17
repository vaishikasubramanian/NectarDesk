"""End-to-end API, RBAC, concurrency, and resilience tests for Stage AI-1.2."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.ai.category_classifier import CategoryPrediction
from app.ai.service import CategoryClassificationService, reset_category_ai_service
from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app, create_app
from app.models import (
    AiClassificationSource,
    Company,
    Notification,
    RoundRobinState,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    TicketStatusHistory,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    round_robin_repository,
    sla_policy_repository,
    ticket_repository,
    user_repository,
)
from app.services import sla_service

TEST_SECRET_KEY = "ai-api-jwt-secret-key-at-least-48-characters-001"
TEST_PEPPER = "ai-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"

STAFF_AI_FIELDS = {
    "ai_predicted_category",
    "ai_predicted_priority",
    "ai_category_confidence",
    "ai_priority_confidence",
    "ai_classification_source",
    "ai_sentiment_label",
    "ai_sentiment_score",
    "is_urgent_or_angry",
    "ai_category_reviewed",
    "ai_priority_reviewed",
    "ai_category_overridden",
    "ai_priority_overridden",
}


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "SECRET_KEY": TEST_SECRET_KEY,
        "INVITATION_PEPPER": TEST_PEPPER,
        "ACCESS_TOKEN_EXPIRE_MINUTES": 60,
        "ENABLE_BACKGROUND_SCHEDULER": False,
        "AI_CATEGORIZATION_ENABLED": True,
        "AI_CATEGORY_MIN_CONFIDENCE": 0.35,
        "AI_CATEGORY_MIN_MARGIN": 0.08,
        "AI_CATEGORY_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _patch_ai_api_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
    cfg = _make_settings(**overrides)
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.ai.service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.ticket_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


@pytest.fixture(autouse=True)
def _reset_ai_singleton() -> Generator[None, None, None]:
    reset_category_ai_service()
    yield
    reset_category_ai_service()


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to savepoint-isolated nectardesk_test_db session."""
    _patch_ai_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_header(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        company_id=user.company_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_actors(db: Session) -> dict:
    """Seed company, contact, customer, assigned/other agents, lead, and admin."""
    company = Company(name="AI Test Corp", domain="aitest.example", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password("AiApiPass!123")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="AI Customer",
        email="customer@aitest.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="AI Contact",
        email="customer@aitest.example",
    )
    agent_primary = user_repository.create(
        db,
        company_id=None,
        full_name="AI Primary Agent",
        email="agent1@aitest.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_other = user_repository.create(
        db,
        company_id=None,
        full_name="AI Other Agent",
        email="agent2@aitest.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="AI Lead",
        email="lead@aitest.example",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="AI Admin",
        email="admin@aitest.example",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_available_for_assignment=False,
    )
    round_robin_repository.get_state_for_update(db)
    db.commit()
    return {
        "company": company,
        "contact": contact,
        "customer": customer,
        "agent_primary": agent_primary,
        "agent_other": agent_other,
        "lead": lead,
        "admin": admin,
    }


def test_ai_openapi_documents_staff_categorization_endpoints(api_client: TestClient) -> None:
    """Verify OpenAPI exposes GET/POST /api/v1/ai/tickets/{ticket_id}/categorize with Bearer auth."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    spec = res.json()
    path = "/api/v1/ai/tickets/{ticket_id}/categorize"
    assert path in spec["paths"]
    assert {"get", "post"}.issubset(set(spec["paths"][path].keys()))
    assert spec["paths"][path]["get"].get("security")
    assert spec["paths"][path]["post"].get("security")


def test_ticket_creation_persists_ai_prediction_preserves_category_and_hides_from_customer(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Ticket creation runs AI without overwriting category and exposes AI metadata only to staff."""
    actors = _seed_actors(db_session)

    # Customer intentionally selects "General" on a clear Billing ticket.
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Duplicate credit card charge on March renewal",
            "description": "Our Visa ending 4418 shows two $299 invoice charges. Please issue a refund PDF receipt.",
            "category": "General",
            "priority": "High",
        },
    )
    assert create_resp.status_code == 201
    cust_created = create_resp.json()
    ticket_id = cust_created["id"]

    # Customer's selected category is strictly preserved and round-robin still ran.
    assert cust_created["category"] == "General"
    assert cust_created["assigned_to_id"] == actors["agent_primary"].id
    assert cust_created["status"] == "Open"
    assert STAFF_AI_FIELDS.isdisjoint(cust_created.keys())

    # Customer detail and list also strip all AI fields.
    cust_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["customer"]),
    )
    assert cust_detail.status_code == 200
    assert STAFF_AI_FIELDS.isdisjoint(cust_detail.json().keys())

    # Staff detail exposes persisted AI metadata cleanly.
    staff_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["agent_primary"]),
    )
    assert staff_detail.status_code == 200
    staff_body = staff_detail.json()
    assert staff_body["category"] == "General"
    assert staff_body["ai_predicted_category"] == "Billing"
    assert staff_body["ai_classification_source"] == "ml_model"
    assert 0.0 <= staff_body["ai_category_confidence"] <= 1.0
    assert staff_body["ai_category_reviewed"] is False
    assert staff_body["ai_category_overridden"] is False


def test_ai_categorize_rbac_object_isolation_and_read_only_get(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Enforce staff-only RBAC, agent assignment scoping, and non-mutating GET behavior."""
    actors = _seed_actors(db_session)

    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["lead"]),
        json={
            "contact_id": actors["contact"].id,
            "title": "SAML SSO Okta signing certificate setup",
            "description": "Need guidance updating X.509 certificate metadata XML and webhook TLS.",
            "category": "Technical",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]
    initial_version = create_resp.json()["version"]

    # Unauthenticated -> 401
    assert api_client.get(f"/api/v1/ai/tickets/{ticket_id}/categorize").status_code == 401
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            json={"version": initial_version},
        ).status_code
        == 401
    )

    # Customer -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(actors["customer"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(actors["customer"]),
            json={"version": initial_version},
        ).status_code
        == 403
    )

    # Other Support Agent (not assigned) -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(actors["agent_other"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(actors["agent_other"]),
            json={"version": initial_version},
        ).status_code
        == 403
    )

    # Assigned Support Agent, Team Lead, and Admin -> 200 on GET without mutating DB/version.
    for staff_actor in (actors["agent_primary"], actors["lead"], actors["admin"]):
        get_resp = api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(staff_actor),
        )
        assert get_resp.status_code == 200
        body = get_resp.json()
        assert body["ticket_id"] == ticket_id
        assert body["version"] == initial_version
        assert body["current_category"] == "Technical"
        assert body["predicted_category"] == "Technical"
        assert body["persisted"] is True

    # Seed a ticket with ai_predicted_category=None directly in DB and verify GET computes
    # a non-persisted live prediction without modifying ticket or version.
    now = sla_service.utc_now()
    sla_fields = sla_service.build_initial_sla_fields(db_session, priority=TicketPriority.LOW, now=now)
    legacy_ticket = ticket_repository.create(
        db_session,
        company_id=actors["company"].id,
        contact_id=actors["contact"].id,
        created_by_user_id=actors["lead"].id,
        assigned_to_id=actors["agent_primary"].id,
        title="Lost MFA device locked out",
        description="Cannot complete two-factor login after replacing smartphone.",
        category=TicketCategory.GENERAL,
        priority=TicketPriority.LOW,
        status=TicketStatus.OPEN,
        created_at=now,
        **sla_fields,
    )
    db_session.commit()
    assert legacy_ticket.ai_predicted_category is None

    live_get = api_client.get(
        f"/api/v1/ai/tickets/{legacy_ticket.id}/categorize",
        headers=_auth_header(actors["lead"]),
    )
    assert live_get.status_code == 200
    live_body = live_get.json()
    assert live_body["predicted_category"] == "Account"
    assert live_body["current_category"] == "General"
    assert live_body["persisted"] is False
    assert live_body["version"] == 1

    db_session.expire_all()
    reloaded_legacy = db_session.get(Ticket, legacy_ticket.id)
    assert reloaded_legacy is not None
    assert reloaded_legacy.ai_predicted_category is None
    assert reloaded_legacy.version == 1

    # Non-existent ticket -> 404
    assert (
        api_client.get(
            "/api/v1/ai/tickets/999999/categorize",
            headers=_auth_header(actors["admin"]),
        ).status_code
        == 404
    )


def test_ai_refresh_optimistic_concurrency_non_overwrite_and_lifecycle_guards(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Refresh uses update_with_version, preserves category/review/SLA/history, and enforces 409/422."""
    actors = _seed_actors(db_session)

    created = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Invoice double billed on subscription",
            "description": "Please refund duplicate VAT charge on corporate credit card.",
            "category": "Account",
            "priority": "High",
        },
    ).json()
    ticket_id = created["id"]
    v1 = created["version"]

    # Snapshot SLA, history, and notification baselines before AI refresh.
    before_ticket = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    before_history_count = db_session.execute(
        select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket_id)
    ).scalars().all()
    before_notif_count = db_session.execute(
        select(Notification).where(Notification.ticket_id == ticket_id)
    ).scalars().all()

    # Staff reviews/edits title (keeping reviewed category "Technical") -> v2.
    patch_resp = api_client.patch(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": v1, "category": "Technical"},
    )
    assert patch_resp.status_code == 200
    v2 = patch_resp.json()["version"]
    assert patch_resp.json()["ai_category_reviewed"] is True
    assert patch_resp.json()["ai_category_overridden"] is True

    # Stale version v1 on POST categorize -> 409 STALE_VERSION.
    stale_resp = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/categorize",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": v1},
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["error"]["code"] == "STALE_VERSION"

    # Valid POST refresh with v2 increments version once -> v3, preserves category & reviewed=True.
    refresh_resp = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/categorize",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": v2},
    )
    assert refresh_resp.status_code == 200
    refreshed = refresh_resp.json()
    assert refreshed["version"] == v2 + 1
    assert refreshed["current_category"] == "Technical"
    assert refreshed["predicted_category"] == "Billing"
    assert refreshed["persisted"] is True
    assert refreshed["ai_category_reviewed"] is True
    assert refreshed["ai_category_overridden"] is True

    # Verify SLA deadlines, status history count, and notification count were untouched.
    after_ticket = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert after_ticket["first_response_due_at"] == before_ticket["first_response_due_at"]
    assert after_ticket["resolution_due_at"] == before_ticket["resolution_due_at"]
    assert after_ticket["first_response_target_minutes"] == before_ticket["first_response_target_minutes"]
    assert after_ticket["resolution_target_minutes"] == before_ticket["resolution_target_minutes"]

    after_history = db_session.execute(
        select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket_id)
    ).scalars().all()
    after_notifs = db_session.execute(
        select(Notification).where(Notification.ticket_id == ticket_id)
    ).scalars().all()
    assert len(after_history) == len(before_history_count)
    assert len(after_notifs) == len(before_notif_count)

    # Extra field / invalid version -> 422
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/categorize",
            headers=_auth_header(actors["lead"]),
            json={"version": v2 + 1, "category": "Billing"},
        ).status_code
        == 422
    )

    # Transition to Resolved -> Closed blocks AI refresh with 422 TICKET_CLOSED.
    res_resp = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"version": v2 + 1, "status": "Resolved"},
    )
    assert res_resp.status_code == 200
    v_res = res_resp.json()["version"]

    close_resp = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"version": v_res, "status": "Closed"},
    )
    assert close_resp.status_code == 200
    v_closed = close_resp.json()["version"]

    closed_ai = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/categorize",
        headers=_auth_header(actors["lead"]),
        json={"version": v_closed},
    )
    assert closed_ai.status_code == 422
    assert closed_ai.json()["error"]["code"] == "TICKET_CLOSED"


def test_disabled_ai_during_ticket_creation_persists_fallback_rules(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When AI ML is disabled via config, ticket creation persists deterministic fallback rules."""
    _patch_ai_api_settings(monkeypatch, AI_CATEGORIZATION_ENABLED=False)
    reset_category_ai_service()
    actors = _seed_actors(db_session)

    resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "App crashes with 500 traceback",
            "description": "Unhandled TypeError freezes the Save button on Safari.",
            "category": "General",
            "priority": "Urgent",
        },
    )
    assert resp.status_code == 201
    ticket_id = resp.json()["id"]
    assert resp.json()["category"] == "General"

    staff_body = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert staff_body["ai_predicted_category"] == "Bug"
    assert staff_body["ai_classification_source"] == AiClassificationSource.FALLBACK_RULES.value
    assert 0.0 <= staff_body["ai_category_confidence"] <= 1.0


def test_unexpected_ai_failures_never_roll_back_real_db_ticket_creation(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Database-backed transaction safety proof: AI runtime/invalid-output errors still commit tickets."""
    _patch_ai_api_settings(monkeypatch)
    SessionFactory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    tag = uuid.uuid4().hex[:8]

    created_company_id: int | None = None
    created_user_ids: list[int] = []
    created_ticket_ids: list[int] = []
    prev_last_agent_id: int | None = None

    setup_db = SessionFactory()
    try:
        assert setup_db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
        rr_state = round_robin_repository.get_state_for_update(setup_db)
        prev_last_agent_id = rr_state.last_assigned_agent_id

        company = Company(name=f"AI Tx Corp {tag}", is_active=True)
        setup_db.add(company)
        setup_db.flush()
        created_company_id = company.id

        pw_hash = hash_password("AiTxSafety!123")
        customer = user_repository.create(
            setup_db,
            company_id=company.id,
            full_name="Tx Customer",
            email=f"tx.cust.{tag}@aitest.example",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        )
        contact = contact_repository.create(
            setup_db,
            company_id=company.id,
            user_id=customer.id,
            full_name="Tx Contact",
            email=f"tx.cust.{tag}@aitest.example",
        )
        agent = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Tx Agent",
            email=f"tx.agent.{tag}@aitest.example",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        lead = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Tx Lead",
            email=f"tx.lead.{tag}@aitest.example",
            password_hash=pw_hash,
            role=UserRole.TEAM_LEAD,
            is_available_for_assignment=False,
        )
        created_user_ids.extend([customer.id, agent.id, lead.id])
        setup_db.commit()
    finally:
        setup_db.close()

    isolated_app = create_app()

    def _override_db() -> Generator[Session, None, None]:
        db = SessionFactory()
        try:
            assert db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
            yield db
        finally:
            db.close()

    isolated_app.dependency_overrides[get_db] = _override_db

    class _RaisingAiService:
        def predict_category(self, title: str, description: str) -> CategoryPrediction:
            raise RuntimeError("Simulated catastrophic AI failure")

    class _InvalidOutputAiService:
        def predict_category(self, title: str, description: str) -> CategoryPrediction:
            return CategoryPrediction(
                predicted_category="Billing",
                confidence=float("nan"),
                source="ml_model",
                is_low_confidence=False,
            )

    try:
        with TestClient(isolated_app) as client:
            cust_headers = {
                "Authorization": f"Bearer {create_access_token(user_id=customer.id, role=UserRole.CUSTOMER, company_id=company.id)}"
            }

            # Case 1: Service raises RuntimeError directly.
            monkeypatch.setattr(
                "app.services.ticket_service.get_category_ai_service",
                lambda: _RaisingAiService(),
            )
            resp_1 = client.post(
                "/api/v1/tickets",
                headers=cust_headers,
                json={
                    "title": "Invoice PDF missing company VAT",
                    "description": "Need updated receipt PDF with tax ID for accounting.",
                    "category": "Billing",
                    "priority": "High",
                },
            )
            assert resp_1.status_code == 201
            t1_id = resp_1.json()["id"]
            created_ticket_ids.append(t1_id)

            # Case 2: Service returns invalid NaN confidence that would otherwise trip CheckConstraint.
            monkeypatch.setattr(
                "app.services.ticket_service.get_category_ai_service",
                lambda: _InvalidOutputAiService(),
            )
            resp_2 = client.post(
                "/api/v1/tickets",
                headers=cust_headers,
                json={
                    "title": "Locked out after MFA reset",
                    "description": "Cannot sign in after changing phone.",
                    "category": "Account",
                    "priority": "Medium",
                },
            )
            assert resp_2.status_code == 201
            t2_id = resp_2.json()["id"]
            created_ticket_ids.append(t2_id)

        # Inspect committed PostgreSQL state independently.
        verify_db = SessionFactory()
        try:
            for tid, expected_cat in ((t1_id, "Billing"), (t2_id, "Account")):
                row = verify_db.get(Ticket, tid)
                assert row is not None
                assert row.category == expected_cat
                assert row.status == TicketStatus.OPEN.value
                assert row.assigned_to_id is not None
                assert row.sla_policy_id is not None
                assert row.first_response_due_at is not None
                assert row.resolution_due_at is not None
                # Zero partial or invalid AI metadata persisted.
                assert row.ai_predicted_category is None
                assert row.ai_category_confidence is None
                assert row.ai_classification_source is None
                assert row.ai_category_reviewed is False
                assert row.ai_category_overridden is False

                history_rows = verify_db.execute(
                    select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == tid)
                ).scalars().all()
                assert {h.to_status for h in history_rows} == {
                    TicketStatus.NEW.value,
                    TicketStatus.OPEN.value,
                }
                notif_rows = verify_db.execute(
                    select(Notification).where(Notification.ticket_id == tid)
                ).scalars().all()
                assert len(notif_rows) >= 1
        finally:
            verify_db.close()
    finally:
        isolated_app.dependency_overrides.clear()
        cleanup_db = SessionFactory()
        try:
            cleanup_db.execute(
                text("UPDATE round_robin_state SET last_assigned_agent_id = :prev"),
                {"prev": prev_last_agent_id},
            )
            if created_ticket_ids:
                cleanup_db.execute(
                    text("DELETE FROM notifications WHERE ticket_id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM ticket_status_history WHERE ticket_id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM ticket_assignments WHERE ticket_id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM tickets WHERE id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
            if created_company_id is not None:
                cleanup_db.execute(
                    text("DELETE FROM contacts WHERE company_id = :cid"),
                    {"cid": created_company_id},
                )
            if created_user_ids:
                cleanup_db.execute(
                    text("DELETE FROM notifications WHERE recipient_user_id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM users WHERE id = ANY(:uids)"),
                    {"uids": created_user_ids},
                )
            if created_company_id is not None:
                cleanup_db.execute(
                    text("DELETE FROM companies WHERE id = :cid"),
                    {"cid": created_company_id},
                )
            cleanup_db.commit()
        finally:
            cleanup_db.close()
