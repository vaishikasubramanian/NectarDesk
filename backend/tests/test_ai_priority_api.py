"""End-to-end API, RBAC, SLA review, concurrency, and resilience tests for Stage AI-2.2."""

from __future__ import annotations

from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.ai.priority_classifier import PriorityPrediction
from app.ai.service import reset_category_ai_service, reset_priority_ai_service
from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app, create_app
from app.models import (
    AiClassificationSource,
    Company,
    Notification,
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
    ticket_repository,
    user_repository,
)
from app.services import sla_service

TEST_SECRET_KEY = "ai-prio-api-jwt-secret-key-at-least-48-chars-001"
TEST_PEPPER = "ai-prio-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"

STAFF_PRIORITY_AI_KEYS = {
    "ai_predicted_priority",
    "ai_priority_confidence",
    "ai_priority_classification_source",
    "ai_priority_reviewed",
    "ai_priority_overridden",
    "ai_sentiment_reviewed",
    "ai_sentiment_overridden",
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
        "AI_PRIORITY_ENABLED": True,
        "AI_PRIORITY_MIN_CONFIDENCE": 0.40,
        "AI_PRIORITY_MIN_MARGIN": 0.08,
        "AI_PRIORITY_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _patch_priority_api_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
    cfg = _make_settings(**overrides)
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.ai.service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.ticket_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


@pytest.fixture(autouse=True)
def _reset_ai_singletons() -> Generator[None, None, None]:
    reset_category_ai_service()
    reset_priority_ai_service()
    yield
    reset_category_ai_service()
    reset_priority_ai_service()


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to savepoint-isolated nectardesk_test_db session."""
    _patch_priority_api_settings(monkeypatch)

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
    company = Company(name="AI Priority Corp", domain="aiprio.example", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password("AiPrioPass!123")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="Priority Customer",
        email="customer@aiprio.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="Priority Contact",
        email="customer@aiprio.example",
    )
    agent_primary = user_repository.create(
        db,
        company_id=None,
        full_name="Priority Primary Agent",
        email="agent1@aiprio.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_other = user_repository.create(
        db,
        company_id=None,
        full_name="Priority Other Agent",
        email="agent2@aiprio.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Priority Lead",
        email="lead@aiprio.example",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Priority Admin",
        email="admin@aiprio.example",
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


def test_ai_priority_openapi_documents_staff_endpoints(api_client: TestClient) -> None:
    """Verify OpenAPI exposes GET/POST /api/v1/ai/tickets/{ticket_id}/priority with Bearer auth."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    spec = res.json()
    path = "/api/v1/ai/tickets/{ticket_id}/priority"
    assert path in spec["paths"]
    assert {"get", "post"}.issubset(set(spec["paths"][path].keys()))
    assert spec["paths"][path]["get"].get("security")
    assert spec["paths"][path]["post"].get("security")


def test_ticket_creation_persists_independent_priority_and_category_sources_hiding_from_customer(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Category uses ML while disabled Priority uses fallback_rules independently on same ticket."""
    _patch_priority_api_settings(
        monkeypatch,
        AI_CATEGORIZATION_ENABLED=True,
        AI_PRIORITY_ENABLED=False,
    )
    reset_category_ai_service()
    reset_priority_ai_service()
    actors = _seed_actors(db_session)

    # 1. Clear Billing text (Category=ml_model) with Priority disabled (Priority=fallback_rules).
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Duplicate credit card charge on March renewal",
            "description": "Our corporate Visa ending in 4418 shows two identical $299 charges on invoice renewal tomorrow. Please refund.",
            "category": "General",
            "priority": "Low",
        },
    )
    assert create_resp.status_code == 201
    cust_json = create_resp.json()
    ticket_id = cust_json["id"]

    # Customer's selected priority is preserved, SLA uses Low (1440 / 4320), AI keys stripped.
    assert cust_json["priority"] == "Low"
    assert cust_json["first_response_target_minutes"] == 1440
    assert cust_json["resolution_target_minutes"] == 4320
    assert STAFF_PRIORITY_AI_KEYS.isdisjoint(cust_json.keys())

    # Staff detail exposes independent category (ml_model) and priority (fallback_rules) sources.
    staff_json = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["agent_primary"]),
    ).json()
    assert staff_json["priority"] == "Low"
    assert staff_json["ai_classification_source"] == AiClassificationSource.ML_MODEL.value
    assert staff_json["ai_predicted_priority"] == TicketPriority.HIGH.value
    assert (
        staff_json["ai_priority_classification_source"]
        == AiClassificationSource.FALLBACK_RULES.value
    )
    assert 0.0 <= staff_json["ai_priority_confidence"] <= 1.0
    assert staff_json["ai_priority_reviewed"] is False
    assert staff_json["ai_priority_overridden"] is False
    assert staff_json["ai_sentiment_reviewed"] is False
    assert staff_json["ai_sentiment_overridden"] is False

    # 2. Reverse configuration: Category disabled (fallback_rules) + Priority enabled (ml_model).
    _patch_priority_api_settings(
        monkeypatch,
        AI_CATEGORIZATION_ENABLED=False,
        AI_PRIORITY_ENABLED=True,
    )
    reset_category_ai_service()
    reset_priority_ai_service()

    create_resp_2 = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Complete production outage — all customer portals unreachable",
            "description": "Every request returns 503 Service Unavailable and all users are locked out right now.",
            "category": "Technical",
            "priority": "Low",
        },
    )
    assert create_resp_2.status_code == 201
    staff_json_2 = api_client.get(
        f"/api/v1/tickets/{create_resp_2.json()['id']}",
        headers=_auth_header(actors["agent_primary"]),
    ).json()
    assert staff_json_2["ai_classification_source"] == AiClassificationSource.FALLBACK_RULES.value
    assert staff_json_2["ai_predicted_priority"] == TicketPriority.URGENT.value
    assert staff_json_2["ai_priority_classification_source"] == AiClassificationSource.ML_MODEL.value


def test_ai_priority_rbac_object_isolation_and_read_only_get(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Enforce staff-only RBAC, agent assignment scoping, and non-mutating GET behavior."""
    actors = _seed_actors(db_session)

    created = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["lead"]),
        json={
            "contact_id": actors["contact"].id,
            "title": "Checkout billing processor dead — zero purchases succeeding",
            "description": "Customers hit 500 crashes globally on every card order right now.",
            "category": "Billing",
            "priority": "Medium",
        },
    ).json()
    ticket_id = created["id"]
    v1 = created["version"]

    # Unauthenticated -> 401
    assert api_client.get(f"/api/v1/ai/tickets/{ticket_id}/priority").status_code == 401
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            json={"version": v1},
        ).status_code
        == 401
    )

    # Customer -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(actors["customer"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(actors["customer"]),
            json={"version": v1},
        ).status_code
        == 403
    )

    # Unassigned Support Agent -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(actors["agent_other"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(actors["agent_other"]),
            json={"version": v1},
        ).status_code
        == 403
    )

    # Assigned Support Agent, Team Lead, Admin -> 200 without mutating DB or version.
    for staff_actor in (actors["agent_primary"], actors["lead"], actors["admin"]):
        get_resp = api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(staff_actor),
        )
        assert get_resp.status_code == 200
        body = get_resp.json()
        assert body["ticket_id"] == ticket_id
        assert body["version"] == v1
        assert body["current_priority"] == "Medium"
        assert body["predicted_priority"] == "Urgent"
        assert body["persisted"] is True

    # Seed legacy ticket with ai_predicted_priority=None and verify non-persisted GET fallback.
    now = sla_service.utc_now()
    sla_fields = sla_service.build_initial_sla_fields(
        db_session,
        priority=TicketPriority.MEDIUM,
        now=now,
    )
    legacy_ticket = ticket_repository.create(
        db_session,
        company_id=actors["company"].id,
        contact_id=actors["contact"].id,
        created_by_user_id=actors["lead"].id,
        assigned_to_id=actors["agent_primary"].id,
        title="Cosmetic spacing typo on help tooltip",
        description="Minor visual typo in settings subtitle, zero functional impact and no rush.",
        category=TicketCategory.GENERAL,
        priority=TicketPriority.MEDIUM,
        status=TicketStatus.OPEN,
        created_at=now,
        **sla_fields,
    )
    db_session.commit()

    live_get = api_client.get(
        f"/api/v1/ai/tickets/{legacy_ticket.id}/priority",
        headers=_auth_header(actors["lead"]),
    )
    assert live_get.status_code == 200
    live_body = live_get.json()
    assert live_body["predicted_priority"] == "Low"
    assert live_body["current_priority"] == "Medium"
    assert live_body["persisted"] is False
    assert live_body["version"] == 1

    db_session.expire_all()
    reloaded_legacy = db_session.get(Ticket, legacy_ticket.id)
    assert reloaded_legacy is not None
    assert reloaded_legacy.ai_predicted_priority is None
    assert reloaded_legacy.ai_priority_classification_source is None
    assert reloaded_legacy.version == 1

    assert (
        api_client.get(
            "/api/v1/ai/tickets/999999/priority",
            headers=_auth_header(actors["admin"]),
        ).status_code
        == 404
    )


def test_ai_priority_refresh_and_staff_patch_acceptance_recalculates_sla(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Test POST refresh (409/422/non-overwrite) plus PATCH priority acceptance & SLA recalc."""
    actors = _seed_actors(db_session)

    created = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "API gateway returning 502 Bad Gateway globally",
            "description": "Every production client endpoint is completely down across regions.",
            "category": "Technical",
            "priority": "Low",
        },
    ).json()
    ticket_id = created["id"]
    v1 = created["version"]

    before_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert before_detail["priority"] == "Low"
    assert before_detail["ai_predicted_priority"] == "Urgent"
    assert before_detail["first_response_target_minutes"] == 1440
    assert before_detail["resolution_target_minutes"] == 4320

    before_history = db_session.execute(
        select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket_id)
    ).scalars().all()
    before_notifs = db_session.execute(
        select(Notification).where(Notification.ticket_id == ticket_id)
    ).scalars().all()

    # 1. Explicit POST refresh on unreviewed ticket -> increments version once, preserves Low & SLA.
    refresh_1 = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/priority",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": v1},
    )
    assert refresh_1.status_code == 200
    r1_body = refresh_1.json()
    assert r1_body["version"] == v1 + 1
    assert r1_body["current_priority"] == "Low"
    assert r1_body["predicted_priority"] == "Urgent"
    assert r1_body["ai_priority_reviewed"] is False
    assert r1_body["ai_priority_overridden"] is False

    # Stale v1 -> 409 STALE_VERSION
    stale = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/priority",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": v1},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "STALE_VERSION"

    # SLA deadlines, status history, and notifications remain untouched by refresh.
    mid_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert mid_detail["first_response_due_at"] == before_detail["first_response_due_at"]
    assert mid_detail["resolution_due_at"] == before_detail["resolution_due_at"]
    assert (
        len(
            db_session.execute(
                select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket_id)
            )
            .scalars()
            .all()
        )
        == len(before_history)
    )
    assert (
        len(
            db_session.execute(
                select(Notification).where(Notification.ticket_id == ticket_id)
            )
            .scalars()
            .all()
        )
        == len(before_notifs)
    )

    # 2. Staff overrides AI Urgent prediction to High via PATCH -> recalculates SLA (240 / 1440).
    patch_high = api_client.patch(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": r1_body["version"], "priority": "High"},
    )
    assert patch_high.status_code == 200
    high_body = patch_high.json()
    assert high_body["priority"] == "High"
    assert high_body["ai_priority_reviewed"] is True
    assert high_body["ai_priority_overridden"] is True
    assert high_body["first_response_target_minutes"] == 240
    assert high_body["resolution_target_minutes"] == 1440
    assert high_body["first_response_due_at"] != before_detail["first_response_due_at"]
    assert high_body["resolution_due_at"] != before_detail["resolution_due_at"]

    # 3. Refresh after staff review -> preserves ticket.priority='High', ai_priority_reviewed=True,
    # SLA targets (240/1440), and keeps ai_priority_overridden=True since prediction ('Urgent') != 'High'.
    refresh_2 = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/priority",
        headers=_auth_header(actors["lead"]),
        json={"version": high_body["version"]},
    )
    assert refresh_2.status_code == 200
    r2_body = refresh_2.json()
    assert r2_body["version"] == high_body["version"] + 1
    assert r2_body["current_priority"] == "High"
    assert r2_body["predicted_priority"] == "Urgent"
    assert r2_body["ai_priority_reviewed"] is True
    assert r2_body["ai_priority_overridden"] is True

    # 4. Staff accepts AI Urgent suggestion via PATCH -> Urgent SLA (60 / 240), overridden=False.
    patch_urgent = api_client.patch(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
        json={"version": r2_body["version"], "priority": "Urgent"},
    )
    assert patch_urgent.status_code == 200
    urgent_body = patch_urgent.json()
    assert urgent_body["priority"] == "Urgent"
    assert urgent_body["ai_priority_reviewed"] is True
    assert urgent_body["ai_priority_overridden"] is False
    assert urgent_body["first_response_target_minutes"] == 60
    assert urgent_body["resolution_target_minutes"] == 240

    # Extra field -> 422; Closed ticket -> 422 TICKET_CLOSED.
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/priority",
            headers=_auth_header(actors["lead"]),
            json={"version": urgent_body["version"], "priority": "Low"},
        ).status_code
        == 422
    )
    res_body = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"version": urgent_body["version"], "status": "Resolved"},
    ).json()
    close_body = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"version": res_body["version"], "status": "Closed"},
    ).json()
    closed_refresh = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/priority",
        headers=_auth_header(actors["lead"]),
        json={"version": close_body["version"]},
    )
    assert closed_refresh.status_code == 422
    assert closed_refresh.json()["error"]["code"] == "TICKET_CLOSED"


def test_unexpected_priority_ai_failures_never_roll_back_real_db_ticket_creation(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real PostgreSQL tx test: invalid/raising priority AI never prevents ticket commit."""
    _patch_priority_api_settings(monkeypatch)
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

        company = Company(name=f"AI Prio Tx {tag}", is_active=True)
        setup_db.add(company)
        setup_db.flush()
        created_company_id = company.id

        pw_hash = hash_password("AiPrioTx!123")
        customer = user_repository.create(
            setup_db,
            company_id=company.id,
            full_name="Prio Tx Customer",
            email=f"prio.cust.{tag}@aiprio.example",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        )
        contact_repository.create(
            setup_db,
            company_id=company.id,
            user_id=customer.id,
            full_name="Prio Tx Contact",
            email=f"prio.cust.{tag}@aiprio.example",
        )
        agent = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Prio Tx Agent",
            email=f"prio.agent.{tag}@aiprio.example",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        lead = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Prio Tx Lead",
            email=f"prio.lead.{tag}@aiprio.example",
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

    class _RaisingPriorityAiService:
        def predict_priority(self, title: str, description: str) -> PriorityPrediction:
            raise RuntimeError("Simulated priority ML crash")

    class _InvalidPriorityOutputsAiService:
        def __init__(self, pred: PriorityPrediction) -> None:
            self._pred = pred

        def predict_priority(self, title: str, description: str) -> PriorityPrediction:
            return self._pred

    try:
        with TestClient(isolated_app) as client:
            headers = {
                "Authorization": f"Bearer {create_access_token(user_id=customer.id, role=UserRole.CUSTOMER, company_id=company.id)}"
            }

            # Case 1: RuntimeError raised by priority service
            monkeypatch.setattr(
                "app.services.ticket_service.get_priority_ai_service",
                lambda: _RaisingPriorityAiService(),
            )
            r1 = client.post(
                "/api/v1/tickets",
                headers=headers,
                json={
                    "title": "Billing invoice PDF failed",
                    "description": "Need updated invoice copy for accounting today.",
                    "category": "Billing",
                    "priority": "High",
                },
            )
            assert r1.status_code == 201
            created_ticket_ids.append(r1.json()["id"])

            # Case 2: Invalid priority label, NaN confidence, invalid source rejected cleanly
            for bad_pred in (
                PriorityPrediction("Extreme", 0.9, "ml_model", False),
                PriorityPrediction("High", float("inf"), "ml_model", False),
                PriorityPrediction("High", 0.7, "unknown_source", False),
            ):
                monkeypatch.setattr(
                    "app.services.ticket_service.get_priority_ai_service",
                    lambda bp=bad_pred: _InvalidPriorityOutputsAiService(bp),
                )
                rx = client.post(
                    "/api/v1/tickets",
                    headers=headers,
                    json={
                        "title": "SSO login verification issue",
                        "description": "SAML handshake errors on login flow.",
                        "category": "Technical",
                        "priority": "Medium",
                    },
                )
                assert rx.status_code == 201
                created_ticket_ids.append(rx.json()["id"])

        verify_db = SessionFactory()
        try:
            for tid in created_ticket_ids:
                row = verify_db.get(Ticket, tid)
                assert row is not None
                assert row.status == TicketStatus.OPEN.value
                assert row.assigned_to_id is not None
                assert row.sla_policy_id is not None
                assert row.first_response_due_at is not None
                assert row.resolution_due_at is not None
                # Zero partial or invalid priority AI metadata persisted.
                assert row.ai_predicted_priority is None
                assert row.ai_priority_confidence is None
                assert row.ai_priority_classification_source is None
                assert row.ai_priority_reviewed is False
                assert row.ai_priority_overridden is False
                # Category AI still functioned independently!
                assert row.ai_predicted_category is not None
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
