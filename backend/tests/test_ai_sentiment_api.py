"""End-to-end API, RBAC, privacy, review, non-version-bump, and resilience tests for Stage AI-2.3."""

from __future__ import annotations

from collections.abc import Generator
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.ai.sentiment_analyzer import SentimentPrediction
from app.ai.service import (
    reset_category_ai_service,
    reset_priority_ai_service,
    reset_sentiment_ai_service,
)
from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app, create_app
from app.models import (
    Company,
    Ticket,
    TicketCategory,
    TicketComment,
    TicketPriority,
    TicketStatus,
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

TEST_SECRET_KEY = "ai-sent-api-jwt-secret-key-at-least-48-chars-001"
TEST_PEPPER = "ai-sent-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"

STAFF_SENTIMENT_KEYS = {
    "ai_sentiment_label",
    "ai_sentiment_score",
    "is_urgent_or_angry",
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
        "AI_SENTIMENT_ENABLED": True,
        "AI_SENTIMENT_MIN_CONFIDENCE": 0.35,
        "AI_SENTIMENT_MIN_MARGIN": 0.05,
        "AI_SENTIMENT_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _patch_sentiment_api_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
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
    reset_sentiment_ai_service()
    yield
    reset_category_ai_service()
    reset_priority_ai_service()
    reset_sentiment_ai_service()


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to savepoint-isolated nectardesk_test_db session."""
    _patch_sentiment_api_settings(monkeypatch)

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
    company = Company(name="AI Sentiment Corp", domain="aisent.example", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password("AiSentPass!123")
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="Sentiment Customer",
        email="customer@aisent.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="Sentiment Contact",
        email="customer@aisent.example",
    )
    agent_primary = user_repository.create(
        db,
        company_id=None,
        full_name="Sentiment Primary Agent",
        email="agent1@aisent.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_other = user_repository.create(
        db,
        company_id=None,
        full_name="Sentiment Other Agent",
        email="agent2@aisent.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Sentiment Lead",
        email="lead@aisent.example",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Sentiment Admin",
        email="admin@aisent.example",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_available_for_assignment=False,
    )
    round_robin_repository.get_state_for_update(db)
    db.commit()
    return {
        "company": company,
        "customer": customer,
        "contact": contact,
        "agent_primary": agent_primary,
        "agent_other": agent_other,
        "lead": lead,
        "admin": admin,
    }


def test_openapi_includes_sentiment_routes_and_schemas(api_client: TestClient) -> None:
    """OpenAPI must register sentiment GET, POST, and PATCH review endpoints cleanly."""
    resp = api_client.get("/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    paths = spec["paths"]

    sentiment_path = "/api/v1/ai/tickets/{ticket_id}/sentiment"
    review_path = "/api/v1/ai/tickets/{ticket_id}/sentiment-review"
    assert sentiment_path in paths
    assert "get" in paths[sentiment_path]
    assert "post" in paths[sentiment_path]
    assert review_path in paths
    assert "patch" in paths[review_path]

    schemas = spec["components"]["schemas"]
    assert "AiSentimentResponse" in schemas
    assert "AiSentimentRefreshRequest" in schemas
    assert "AiSentimentReviewRequest" in schemas


def test_ticket_creation_persists_sentiment_and_enforces_customer_privacy(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Ticket creation computes initial sentiment/urgency while hiding it from Customers."""
    actors = _seed_actors(db_session)

    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Total production outage right now — unacceptable!",
            "description": (
                "Our team is furious and completely blocked! Production is down for hours. "
                "Escalate immediately or we cancel our contract."
            ),
            "category": "Technical",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    for hidden_key in STAFF_SENTIMENT_KEYS:
        assert hidden_key not in created

    ticket_id = created["id"]

    # Customer list & detail also exclude all sentiment and urgency keys.
    cust_list = api_client.get(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
    )
    assert cust_list.status_code == 200
    for item in cust_list.json()["items"]:
        for hidden_key in STAFF_SENTIMENT_KEYS:
            assert hidden_key not in item

    cust_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["customer"]),
    )
    assert cust_detail.status_code == 200
    for hidden_key in STAFF_SENTIMENT_KEYS:
        assert hidden_key not in cust_detail.json()

    # Staff detail & urgent filter expose persisted sentiment and urgency.
    staff_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    )
    assert staff_detail.status_code == 200
    staff_body = staff_detail.json()
    assert staff_body["ai_sentiment_label"] in {"Angry", "Negative"}
    assert -1.0 <= staff_body["ai_sentiment_score"] <= 1.0
    assert staff_body["is_urgent_or_angry"] is True
    assert staff_body["ai_sentiment_reviewed"] is False
    assert staff_body["ai_sentiment_overridden"] is False

    urgent_filter = api_client.get(
        "/api/v1/tickets?is_urgent_or_angry=true",
        headers=_auth_header(actors["lead"]),
    )
    assert urgent_filter.status_code == 200
    assert [row["id"] for row in urgent_filter.json()["items"]] == [ticket_id]


def test_customer_public_reply_updates_sentiment_without_version_bump_and_ignores_internal_notes(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Customer public replies refresh sentiment with zero version bump; internal/staff notes do not."""
    actors = _seed_actors(db_session)

    # Create a calm initial ticket -> assigned to agent_primary (status=Open, version=1).
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Question regarding export schedule settings",
            "description": "Could you please clarify how weekly CSV reports are scheduled?",
            "category": "General",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    # Staff internal note with furious language MUST NEVER be analyzed for sentiment.
    internal_resp = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["agent_primary"]),
        json={
            "body": "Internal escalation watch: customer might become furious and demand a lawsuit!",
            "is_internal": True,
        },
    )
    assert internal_resp.status_code == 201

    sent_after_internal = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert sent_after_internal["analyzed_source"] == "ticket_body"
    assert sent_after_internal["analyzed_comment_id"] is None
    assert sent_after_internal["is_urgent_or_angry"] is False

    # Staff public reply first response bumps version (1 -> 2), still MUST NOT change sentiment input.
    staff_reply = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["agent_primary"]),
        json={
            "body": "Here is our documentation link for weekly CSV scheduling.",
            "is_internal": False,
        },
    )
    assert staff_reply.status_code == 201

    detail_before_cust_reply = api_client.get(
        f"/api/v1/tickets/{ticket_id}",
        headers=_auth_header(actors["lead"]),
    ).json()
    version_before_cust_reply = detail_before_cust_reply["version"]
    assert version_before_cust_reply == 2

    # Customer public reply expressing gratitude -> Positive, analyzed_source='customer_comment',
    # and Ticket.version MUST stay 2 (no version bump from background sentiment update).
    cust_happy = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["customer"]),
        json={"body": "Thank you so much! That worked smoothly and I really appreciate the help!"},
    )
    assert cust_happy.status_code == 201
    happy_comment_id = cust_happy.json()["id"]

    sent_after_happy = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert sent_after_happy["sentiment_label"] == "Positive"
    assert sent_after_happy["sentiment_score"] > 0.0
    assert sent_after_happy["is_urgent_or_angry"] is False
    assert sent_after_happy["analyzed_source"] == "customer_comment"
    assert sent_after_happy["analyzed_comment_id"] == happy_comment_id
    assert sent_after_happy["version"] == version_before_cust_reply

    # Subsequent angry Customer public reply overrides latest sentiment & urgency, still zero version bump.
    cust_angry = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["customer"]),
        json={
            "body": (
                "Update: everything is completely down again! This outage is unacceptable "
                "and we need escalation immediately!!"
            )
        },
    )
    assert cust_angry.status_code == 201
    angry_comment_id = cust_angry.json()["id"]

    sent_after_angry = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["lead"]),
    ).json()
    assert sent_after_angry["sentiment_label"] in {"Angry", "Negative"}
    assert sent_after_angry["sentiment_score"] < 0.0
    assert sent_after_angry["is_urgent_or_angry"] is True
    assert sent_after_angry["analyzed_source"] == "customer_comment"
    assert sent_after_angry["analyzed_comment_id"] == angry_comment_id
    assert sent_after_angry["version"] == version_before_cust_reply


def test_get_sentiment_is_strictly_read_only_and_enforces_rbac(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify RBAC on sentiment endpoints and zero DB writes during legacy GET fallback."""
    actors = _seed_actors(db_session)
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
        title="Routine account contact question",
        description="Need confirmation of account profile details.",
        category=TicketCategory.ACCOUNT,
        priority=TicketPriority.MEDIUM,
        status=TicketStatus.OPEN,
        created_at=now,
        **sla_fields,
    )
    db_session.flush()
    cust_comment = TicketComment(
        ticket_id=legacy_ticket.id,
        author_id=actors["customer"].id,
        body="Thank you for checking! Everything looks great and works smoothly.",
        is_internal=False,
        created_at=now,
    )
    staff_internal = TicketComment(
        ticket_id=legacy_ticket.id,
        author_id=actors["agent_primary"].id,
        body="Internal note: test outage lawsuit furious keywords ignored.",
        is_internal=True,
        created_at=now,
    )
    db_session.add_all([cust_comment, staff_internal])
    db_session.commit()

    # Unauthenticated -> 401
    assert api_client.get(f"/api/v1/ai/tickets/{legacy_ticket.id}/sentiment").status_code == 401
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{legacy_ticket.id}/sentiment",
            json={"version": 1},
        ).status_code
        == 401
    )
    assert (
        api_client.patch(
            f"/api/v1/ai/tickets/{legacy_ticket.id}/sentiment-review",
            json={"version": 1, "sentiment_label": "Positive"},
        ).status_code
        == 401
    )

    # Customer -> 403 across all sentiment endpoints
    for method, suffix, payload in (
        ("get", "sentiment", None),
        ("post", "sentiment", {"version": 1}),
        ("patch", "sentiment-review", {"version": 1, "sentiment_label": "Positive"}),
    ):
        resp = getattr(api_client, method)(
            f"/api/v1/ai/tickets/{legacy_ticket.id}/{suffix}",
            headers=_auth_header(actors["customer"]),
            **({"json": payload} if payload is not None else {}),
        )
        assert resp.status_code == 403

    # Unassigned Support Agent -> 403 across all sentiment endpoints
    for method, suffix, payload in (
        ("get", "sentiment", None),
        ("post", "sentiment", {"version": 1}),
        ("patch", "sentiment-review", {"version": 1, "sentiment_label": "Positive"}),
    ):
        resp = getattr(api_client, method)(
            f"/api/v1/ai/tickets/{legacy_ticket.id}/{suffix}",
            headers=_auth_header(actors["agent_other"]),
            **({"json": payload} if payload is not None else {}),
        )
        assert resp.status_code == 403

    # Assigned Agent, Team Lead, and Admin -> 200 read-only live evaluation on customer comment.
    for staff_actor in (actors["agent_primary"], actors["lead"], actors["admin"]):
        live_get = api_client.get(
            f"/api/v1/ai/tickets/{legacy_ticket.id}/sentiment",
            headers=_auth_header(staff_actor),
        )
        assert live_get.status_code == 200
        body = live_get.json()
        assert body["sentiment_label"] == "Positive"
        assert body["is_urgent_or_angry"] is False
        assert body["persisted"] is False
        assert body["analyzed_source"] == "customer_comment"
        assert body["analyzed_comment_id"] == cust_comment.id
        assert body["version"] == 1

    db_session.expire_all()
    reloaded = db_session.get(Ticket, legacy_ticket.id)
    assert reloaded is not None
    assert reloaded.ai_sentiment_label is None
    assert reloaded.ai_sentiment_score is None
    assert reloaded.is_urgent_or_angry is False
    assert reloaded.version == 1

    assert (
        api_client.get(
            "/api/v1/ai/tickets/999999/sentiment",
            headers=_auth_header(actors["admin"]),
        ).status_code
        == 404
    )


def test_review_sentiment_prevents_overwrite_and_blocks_refresh(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Staff sentiment review prevents Customer-reply overwrite and rejects POST refresh with 422."""
    actors = _seed_actors(db_session)

    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["customer"]),
        json={
            "title": "Invoice copy requested",
            "description": "Can I get our latest billing PDF sent over when you have time?",
            "category": "Billing",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    # Explicit POST refresh on unreviewed ticket increments version 1 -> 2.
    refresh_resp = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["agent_primary"]),
        json={"version": 1},
    )
    assert refresh_resp.status_code == 200
    assert refresh_resp.json()["version"] == 2
    assert refresh_resp.json()["persisted"] is True

    # Stale version rejected with 409 on both refresh and review.
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/sentiment",
            headers=_auth_header(actors["lead"]),
            json={"version": 1},
        ).status_code
        == 409
    )
    assert (
        api_client.patch(
            f"/api/v1/ai/tickets/{ticket_id}/sentiment-review",
            headers=_auth_header(actors["lead"]),
            json={"version": 1, "sentiment_label": "Negative", "is_urgent_or_angry": True},
        ).status_code
        == 409
    )

    # Empty review payload & bad field types rejected cleanly (422).
    assert (
        api_client.patch(
            f"/api/v1/ai/tickets/{ticket_id}/sentiment-review",
            headers=_auth_header(actors["lead"]),
            json={"version": 2},
        ).status_code
        == 422
    )
    assert (
        api_client.patch(
            f"/api/v1/ai/tickets/{ticket_id}/sentiment-review",
            headers=_auth_header(actors["lead"]),
            json={"version": True, "sentiment_label": "Positive"},
        ).status_code
        == 422
    )
    assert (
        api_client.patch(
            f"/api/v1/ai/tickets/{ticket_id}/sentiment-review",
            headers=_auth_header(actors["lead"]),
            json={"version": 2, "is_urgent_or_angry": "yes"},
        ).status_code
        == 422
    )

    # Valid review override -> version 2 -> 3, reviewed=True, overridden=True.
    review_resp = api_client.patch(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment-review",
        headers=_auth_header(actors["lead"]),
        json={"version": 2, "sentiment_label": "Angry", "is_urgent_or_angry": True},
    )
    assert review_resp.status_code == 200
    reviewed = review_resp.json()
    assert reviewed["version"] == 3
    assert reviewed["sentiment_label"] == "Angry"
    assert reviewed["is_urgent_or_angry"] is True
    assert reviewed["ai_sentiment_reviewed"] is True
    assert reviewed["ai_sentiment_overridden"] is True

    # New cheerful Customer reply MUST NOT overwrite staff-reviewed sentiment or urgency.
    cust_reply = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["customer"]),
        json={"body": "Thanks so much, all good now, appreciate the awesome quick help!"},
    )
    assert cust_reply.status_code == 201

    after_cust = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["admin"]),
    ).json()
    assert after_cust["sentiment_label"] == "Angry"
    assert after_cust["is_urgent_or_angry"] is True
    assert after_cust["ai_sentiment_reviewed"] is True
    assert after_cust["version"] == 3

    # POST refresh on reviewed ticket MUST reject with 422 SENTIMENT_ALREADY_REVIEWED.
    blocked_refresh = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/sentiment",
        headers=_auth_header(actors["admin"]),
        json={"version": 3},
    )
    assert blocked_refresh.status_code == 422
    assert blocked_refresh.json()["error"]["code"] == "SENTIMENT_ALREADY_REVIEWED"

    # Closed ticket rejects both refresh and review with 422 TICKET_CLOSED.
    resolve_resp = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"status": "Resolved", "version": 3, "note": "Resolved"},
    )
    assert resolve_resp.status_code == 200
    close_resp = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(actors["lead"]),
        json={"status": "Closed", "version": 4, "note": "Closed"},
    )
    assert close_resp.status_code == 200

    for method, suffix, payload in (
        ("post", "sentiment", {"version": 5}),
        ("patch", "sentiment-review", {"version": 5, "sentiment_label": "Neutral"}),
    ):
        closed_attempt = getattr(api_client, method)(
            f"/api/v1/ai/tickets/{ticket_id}/{suffix}",
            headers=_auth_header(actors["lead"]),
            json=payload,
        )
        assert closed_attempt.status_code == 422
        assert closed_attempt.json()["error"]["code"] == "TICKET_CLOSED"


def test_ai_sentiment_failures_never_block_ticket_or_comment_in_real_db(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real DB commits must succeed cleanly when sentiment inference throws or returns invalid outputs."""
    SessionFactory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    _patch_sentiment_api_settings(monkeypatch)

    suffix = uuid.uuid4().hex[:8]
    created_ticket_ids: list[int] = []
    created_user_ids: list[int] = []
    created_company_id: int | None = None
    prev_last_agent_id: int | None = None

    setup_db = SessionFactory()
    try:
        assert setup_db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
        rr_state = round_robin_repository.get_state_for_update(setup_db)
        prev_last_agent_id = rr_state.last_assigned_agent_id

        company = Company(
            name=f"Sentiment Resilience Corp {suffix}",
            domain=f"sent-res-{suffix}.example",
            is_active=True,
        )
        setup_db.add(company)
        setup_db.flush()
        created_company_id = company.id

        pw_hash = hash_password("Resilience!123")
        customer = user_repository.create(
            setup_db,
            company_id=company.id,
            full_name="Resilience Customer",
            email=f"cust-{suffix}@sent-res.example",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        )
        created_user_ids.append(customer.id)
        contact_repository.create(
            setup_db,
            company_id=company.id,
            user_id=customer.id,
            full_name="Resilience Contact",
            email=f"cust-{suffix}@sent-res.example",
        )
        agent = user_repository.create(
            setup_db,
            company_id=None,
            full_name="Resilience Agent",
            email=f"agent-{suffix}@sent-res.example",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        created_user_ids.append(agent.id)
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

    class _RaisingSentimentAiService:
        def analyze_text(self, text_value: str) -> SentimentPrediction:
            raise RuntimeError("Simulated sentiment analyzer crash")

    class _InvalidSentimentOutputsAiService:
        def __init__(self, pred: SentimentPrediction) -> None:
            self._pred = pred

        def analyze_text(self, text_value: str) -> SentimentPrediction:
            return self._pred

    try:
        with TestClient(isolated_app) as client:
            headers = {
                "Authorization": f"Bearer {create_access_token(user_id=customer.id, role=UserRole.CUSTOMER, company_id=company.id)}"
            }

            # Case 1: RuntimeError on ticket creation AND on Customer public reply.
            monkeypatch.setattr(
                "app.services.ticket_service.get_sentiment_ai_service",
                lambda: _RaisingSentimentAiService(),
            )
            r1 = client.post(
                "/api/v1/tickets",
                headers=headers,
                json={
                    "title": "Invoice payment portal error",
                    "description": "Receiving timeout when submitting billing payment.",
                    "category": "Billing",
                    "priority": "High",
                },
            )
            assert r1.status_code == 201
            t1_id = r1.json()["id"]
            created_ticket_ids.append(t1_id)

            c1 = client.post(
                f"/api/v1/tickets/{t1_id}/comments",
                headers=headers,
                json={"body": "Follow-up from customer while sentiment model is failing."},
            )
            assert c1.status_code == 201

            # Case 2: Invalid sentiment label, NaN score, out-of-range score, invalid source.
            for bad_pred in (
                SentimentPrediction("Furious", -0.8, True, "ml_model", False),
                SentimentPrediction("Negative", float("nan"), False, "ml_model", False),
                SentimentPrediction("Positive", 2.5, False, "ml_model", False),
                SentimentPrediction("Angry", -0.9, True, "unknown_source", False),
            ):
                monkeypatch.setattr(
                    "app.services.ticket_service.get_sentiment_ai_service",
                    lambda bp=bad_pred: _InvalidSentimentOutputsAiService(bp),
                )
                rx = client.post(
                    "/api/v1/tickets",
                    headers=headers,
                    json={
                        "title": "SSO login callback verification issue",
                        "description": "SAML handshake errors on login flow.",
                        "category": "Technical",
                        "priority": "Medium",
                    },
                )
                assert rx.status_code == 201
                tid = rx.json()["id"]
                created_ticket_ids.append(tid)

                cx = client.post(
                    f"/api/v1/tickets/{tid}/comments",
                    headers=headers,
                    json={"body": "Customer reply under malformed AI output."},
                )
                assert cx.status_code == 201

        verify_db = SessionFactory()
        try:
            for tid in created_ticket_ids:
                row = verify_db.get(Ticket, tid)
                assert row is not None
                assert row.status == TicketStatus.OPEN.value
                assert row.assigned_to_id is not None
                assert row.sla_policy_id is not None
                assert row.ai_sentiment_label is None
                assert row.ai_sentiment_score is None
                assert row.is_urgent_or_angry is False
                assert row.ai_sentiment_reviewed is False
                assert row.ai_sentiment_overridden is False
                # Comment was still committed cleanly.
                comments = verify_db.scalars(
                    select(TicketComment).where(TicketComment.ticket_id == tid)
                ).all()
                assert len(comments) == 1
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
                    text("DELETE FROM ticket_comments WHERE ticket_id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM ticket_sla_pauses WHERE ticket_id = ANY(:tids)"),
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


def test_sentiment_metadata_db_failure_preserves_customer_comment_and_sla_in_real_db(
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real PostgreSQL error inside update_ai_sentiment_metadata must roll back only its savepoint."""
    from app.models import Notification, TicketSlaPause, TicketStatusHistory

    SessionFactory = sessionmaker(bind=test_engine, autoflush=False, expire_on_commit=False)
    _patch_sentiment_api_settings(monkeypatch)

    suffix = uuid.uuid4().hex[:8]
    created_ticket_ids: list[int] = []
    created_user_ids: list[int] = []
    created_company_id: int | None = None
    prev_last_agent_id: int | None = None

    setup_db = SessionFactory()
    try:
        assert setup_db.execute(text("SELECT current_database()")).scalar_one() == "nectardesk_test_db"
        rr_state = round_robin_repository.get_state_for_update(setup_db)
        prev_last_agent_id = rr_state.last_assigned_agent_id

        company = Company(
            name=f"Sentiment DB Failure Corp {suffix}",
            domain=f"sent-dbfail-{suffix}.example",
            is_active=True,
        )
        setup_db.add(company)
        setup_db.flush()
        created_company_id = company.id

        pw_hash = hash_password("DbFailure!123")
        customer = user_repository.create(
            setup_db,
            company_id=company.id,
            full_name="DB Fail Customer",
            email=f"cust-{suffix}@sent-dbfail.example",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        )
        created_user_ids.append(customer.id)
        contact_repository.create(
            setup_db,
            company_id=company.id,
            user_id=customer.id,
            full_name="DB Fail Contact",
            email=f"cust-{suffix}@sent-dbfail.example",
        )
        agent = user_repository.create(
            setup_db,
            company_id=None,
            full_name="DB Fail Agent",
            email=f"agent-{suffix}@sent-dbfail.example",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_active=True,
            is_available_for_assignment=True,
        )
        created_user_ids.append(agent.id)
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

    try:
        with TestClient(isolated_app) as client:
            cust_headers = _auth_header(customer)
            agent_headers = _auth_header(agent)

            # Create calm initial ticket (auto-assigned Open, v1).
            t_resp = client.post(
                "/api/v1/tickets",
                headers=cust_headers,
                json={
                    "title": "Routine export question",
                    "description": "Just checking schedule options when available.",
                    "category": "General",
                    "priority": "Medium",
                },
            )
            assert t_resp.status_code == 201
            ticket_id = t_resp.json()["id"]
            created_ticket_ids.append(ticket_id)

            # Transition ticket to Waiting on Customer (starts SLA pause, v1 -> v2).
            wait_resp = client.post(
                f"/api/v1/tickets/{ticket_id}/status",
                headers=agent_headers,
                json={"status": "Waiting on Customer", "version": 1, "note": "Need customer detail"},
            )
            assert wait_resp.status_code == 200

            # Capture initial persisted sentiment right before injecting the real PostgreSQL failure.
            pre_sent = client.get(
                f"/api/v1/ai/tickets/{ticket_id}/sentiment",
                headers=agent_headers,
            ).json()
            orig_label = pre_sent["sentiment_label"]
            orig_score = pre_sent["sentiment_score"]
            orig_urgent = pre_sent["is_urgent_or_angry"]

            # Inject a REAL PostgreSQL constraint/statement error inside update_ai_sentiment_metadata
            # using the live connection (aborts the inner statement unless savepoint rolls it back).
            def _failing_metadata_update(
                db: Session,
                *,
                ticket_id: int,
                values: dict[str, object],
            ) -> bool:
                db.execute(
                    text(
                        "UPDATE tickets SET ai_sentiment_label = 'InvalidConstraintValue' "
                        "WHERE id = :tid"
                    ),
                    {"tid": ticket_id},
                )
                return True

            monkeypatch.setattr(
                "app.services.comment_service.ticket_repository.update_ai_sentiment_metadata",
                _failing_metadata_update,
            )

            reply_resp = client.post(
                f"/api/v1/tickets/{ticket_id}/comments",
                headers=cust_headers,
                json={
                    "body": (
                        "Production outage right now!! Everything is down and unacceptable, "
                        "escalate immediately!!"
                    )
                },
            )
            assert reply_resp.status_code == 201
            reply_id = reply_resp.json()["id"]

        # Verify committed PostgreSQL state directly in a fresh session.
        verify_db = SessionFactory()
        try:
            ticket_row = verify_db.get(Ticket, ticket_id)
            assert ticket_row is not None
            # Status transitioned Waiting on Customer -> In Progress, SLA resumed, version 2 -> 3.
            assert ticket_row.status == TicketStatus.IN_PROGRESS.value
            assert ticket_row.sla_paused_at is None
            assert ticket_row.version == 3
            # Failed sentiment metadata update rolled back cleanly via savepoint; original preserved.
            assert ticket_row.ai_sentiment_label == orig_label
            assert ticket_row.ai_sentiment_score == orig_score
            assert ticket_row.is_urgent_or_angry is orig_urgent

            # Customer comment was committed.
            comment_row = verify_db.get(TicketComment, reply_id)
            assert comment_row is not None
            assert comment_row.ticket_id == ticket_id

            # SLA pause closed & status history recorded.
            pauses = verify_db.scalars(
                select(TicketSlaPause).where(TicketSlaPause.ticket_id == ticket_id)
            ).all()
            assert len(pauses) == 1
            assert pauses[0].resumed_at is not None

            history = verify_db.scalars(
                select(TicketStatusHistory).where(TicketStatusHistory.ticket_id == ticket_id)
            ).all()
            assert any(h.to_status == TicketStatus.IN_PROGRESS.value for h in history)

            # Reply notification committed for assigned Support Agent.
            notifs = verify_db.scalars(
                select(Notification).where(
                    Notification.ticket_id == ticket_id,
                    Notification.recipient_user_id == agent.id,
                    Notification.event_type == "ticket_reply",
                )
            ).all()
            assert len(notifs) == 1

            # Verify DB session executes follow-up queries cleanly.
            assert verify_db.execute(text("SELECT 1")).scalar_one() == 1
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
                    text("DELETE FROM ticket_comments WHERE ticket_id = ANY(:tids)"),
                    {"tids": created_ticket_ids},
                )
                cleanup_db.execute(
                    text("DELETE FROM ticket_sla_pauses WHERE ticket_id = ANY(:tids)"),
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
