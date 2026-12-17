"""End-to-end API, RBAC, company isolation, redaction, draft-only, and fallback tests for Stage AI-2.4."""

from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.service import (
    reset_category_ai_service,
    reset_priority_ai_service,
    reset_reply_ai_service,
    reset_sentiment_ai_service,
)
from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import (
    Company,
    Notification,
    Ticket,
    TicketCategory,
    TicketComment,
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

TEST_SECRET_KEY = "ai-reply-api-jwt-secret-key-at-least-48-chars-001"
TEST_PEPPER = "ai-reply-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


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
        "AI_REPLY_SUGGESTIONS_ENABLED": True,
        "AI_REPLY_MIN_SIMILARITY": 0.20,
        "AI_REPLY_TOP_K": 3,
        "AI_REPLY_MAX_CANDIDATES": 100,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def _patch_reply_api_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> Settings:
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
    reset_reply_ai_service()
    yield
    reset_category_ai_service()
    reset_priority_ai_service()
    reset_sentiment_ai_service()
    reset_reply_ai_service()


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to savepoint-isolated nectardesk_test_db session."""
    _patch_reply_api_settings(monkeypatch)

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


def _seed_two_company_actors(db: Session) -> dict:
    """Seed two isolated companies plus assigned/unassigned agents, lead, and admin."""
    comp_a = Company(name="Reply Alpha Inc", domain="alpha-reply.example", is_active=True)
    comp_b = Company(name="Reply Beta LLC", domain="beta-reply.example", is_active=True)
    db.add_all([comp_a, comp_b])
    db.flush()

    pw_hash = hash_password("AiReplyPass!123")
    cust_a = user_repository.create(
        db,
        company_id=comp_a.id,
        full_name="Jordan Taylor",
        email="jordan@alpha-reply.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_a = contact_repository.create(
        db,
        company_id=comp_a.id,
        user_id=cust_a.id,
        full_name="Jordan Taylor",
        email="jordan@alpha-reply.example",
    )
    cust_b = user_repository.create(
        db,
        company_id=comp_b.id,
        full_name="Morgan Lee",
        email="morgan@beta-reply.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_b = contact_repository.create(
        db,
        company_id=comp_b.id,
        user_id=cust_b.id,
        full_name="Morgan Lee",
        email="morgan@beta-reply.example",
    )
    agent_primary = user_repository.create(
        db,
        company_id=None,
        full_name="Reply Primary Agent",
        email="agent1@reply.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_other = user_repository.create(
        db,
        company_id=None,
        full_name="Reply Other Agent",
        email="agent2@reply.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Reply Lead",
        email="lead@reply.example",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Reply Admin",
        email="admin@reply.example",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_available_for_assignment=False,
    )
    round_robin_repository.get_state_for_update(db)
    db.commit()
    return {
        "comp_a": comp_a,
        "comp_b": comp_b,
        "cust_a": cust_a,
        "contact_a": contact_a,
        "cust_b": cust_b,
        "contact_b": contact_b,
        "agent_primary": agent_primary,
        "agent_other": agent_other,
        "lead": lead,
        "admin": admin,
    }


def test_openapi_includes_reply_suggestion_endpoints_and_schemas(api_client: TestClient) -> None:
    """OpenAPI must register GET/POST reply-suggestion endpoints and response schemas."""
    resp = api_client.get("/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    path = "/api/v1/ai/tickets/{ticket_id}/reply-suggestion"
    assert path in spec["paths"]
    assert {"get", "post"}.issubset(set(spec["paths"][path].keys()))

    schemas = spec["components"]["schemas"]
    assert "AiReplySuggestionResponse" in schemas
    assert "AiReplySuggestionRequest" in schemas
    assert "AiSimilarResolutionReference" in schemas


def test_reply_suggestion_rbac_and_validation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify 401, Customer 403, unassigned agent 403, 404, 422 extra-field, and allowed staff 200."""
    actors = _seed_two_company_actors(db_session)
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["cust_a"]),
        json={
            "title": "Invoice PDF formatting error",
            "description": "Billing tax address looks inaccurate on monthly invoice PDF.",
            "category": "Billing",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    # Unauthenticated -> 401
    assert api_client.get(f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion").status_code == 401
    assert api_client.post(f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion").status_code == 401

    # Customer -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actors["cust_a"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actors["cust_a"]),
        ).status_code
        == 403
    )

    # Unassigned Support Agent -> 403
    assert (
        api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actors["agent_other"]),
        ).status_code
        == 403
    )
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actors["agent_other"]),
        ).status_code
        == 403
    )

    # Extra unexpected JSON keys rejected -> 422
    assert (
        api_client.post(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actors["lead"]),
            json={"unexpected_field": True},
        ).status_code
        == 422
    )

    # Not found -> 404
    assert (
        api_client.get(
            "/api/v1/ai/tickets/999999/reply-suggestion",
            headers=_auth_header(actors["admin"]),
        ).status_code
        == 404
    )

    # Assigned Support Agent, Team Lead, Admin -> 200 fallback template (no resolved history yet)
    for actor in (actors["agent_primary"], actors["lead"], actors["admin"]):
        get_resp = api_client.get(
            f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
            headers=_auth_header(actor),
        )
        assert get_resp.status_code == 200
        body = get_resp.json()
        assert body["ticket_id"] == ticket_id
        assert body["source"] == "fallback_template"
        assert body["is_draft_only"] is True
        assert body["fallback_reason"] == "no_resolved_history"
        assert body["similar_tickets"] == []


def test_same_company_tfidf_grounding_sanitization_and_company_isolation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Matches same-company resolved public staff replies only, never cross-company or internal notes."""
    actors = _seed_two_company_actors(db_session)
    now = sla_service.utc_now()
    sla_fields = sla_service.build_initial_sla_fields(
        db_session,
        priority=TicketPriority.HIGH,
        now=now,
    )

    # 1. Company B has an IDENTICAL resolved ticket — MUST NEVER leak to Company A!
    comp_b_resolved = ticket_repository.create(
        db_session,
        company_id=actors["comp_b"].id,
        contact_id=actors["contact_b"].id,
        created_by_user_id=actors["cust_b"].id,
        assigned_to_id=actors["agent_primary"].id,
        title="SAML SSO login not working after certificate update",
        description="Users cannot authenticate over SAML after rotating IdP certificate.",
        category=TicketCategory.ACCOUNT,
        priority=TicketPriority.HIGH,
        status=TicketStatus.OPEN,
        created_at=now - timedelta(days=3),
        **sla_fields,
    )
    comp_b_resolved.status = TicketStatus.CLOSED.value
    comp_b_resolved.resolved_at = now - timedelta(days=2)
    comp_b_resolved.closed_at = now - timedelta(days=1)
    db_session.flush()
    db_session.add(
        TicketComment(
            ticket_id=comp_b_resolved.id,
            author_id=actors["agent_primary"].id,
            body="Company B secret resolution: update Beta tenant gateway key.",
            is_internal=False,
            created_at=now - timedelta(days=2),
        )
    )
    db_session.commit()

    # Create active Company A ticket matching Company B's topic
    create_a = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["cust_a"]),
        json={
            "title": "SAML SSO login not working after IdP certificate update",
            "description": "Our staff cannot authenticate over SAML after rotating our certificate.",
            "category": "Account",
            "priority": "High",
        },
    )
    assert create_a.status_code == 201
    ticket_a_id = create_a.json()["id"]

    # Company A has zero resolved tickets -> Company B MUST be ignored cleanly
    isolated_resp = api_client.get(
        f"/api/v1/ai/tickets/{ticket_a_id}/reply-suggestion",
        headers=_auth_header(actors["lead"]),
    )
    assert isolated_resp.status_code == 200
    isolated_body = isolated_resp.json()
    assert isolated_body["source"] == "fallback_template"
    assert isolated_body["fallback_reason"] == "no_resolved_history"
    assert isolated_body["similar_tickets"] == []
    assert "Company B" not in isolated_body["draft_body"]
    assert "Beta tenant gateway" not in isolated_body["draft_body"]

    # 2. Add a Company A resolved ticket with BOTH a sensitive title, an internal note, AND a public resolution containing PII/URL/secrets
    comp_a_resolved = ticket_repository.create(
        db_session,
        company_id=actors["comp_a"].id,
        contact_id=actors["contact_a"].id,
        created_by_user_id=actors["cust_a"].id,
        assigned_to_id=actors["agent_primary"].id,
        title="SAML SSO login failing for alice.smith@alpha-reply.example key AKIAIOSFODNN7EXAMPLE",
        description="Users cannot complete SAML SSO login when old certificate expires.",
        category=TicketCategory.ACCOUNT,
        priority=TicketPriority.HIGH,
        status=TicketStatus.OPEN,
        created_at=now - timedelta(days=5),
        **sla_fields,
    )
    comp_a_resolved.status = TicketStatus.RESOLVED.value
    comp_a_resolved.resolved_at = now - timedelta(days=1)
    db_session.flush()
    db_session.add_all(
        [
            TicketComment(
                ticket_id=comp_a_resolved.id,
                author_id=actors["agent_primary"].id,
                body=(
                    "Hi Alice Smith, Re-upload the active X.509 certificate under Security -> "
                    "SSO Settings and clear the IdP cache. Check Ticket #771 at "
                    "https://alpha.internal.example/reset?token=secret99 or email "
                    "alice.smith@alpha-reply.example. Thanks, Agent Bob"
                ),
                is_internal=False,
                created_at=now - timedelta(days=1),
            ),
            TicketComment(
                ticket_id=comp_a_resolved.id,
                author_id=actors["agent_primary"].id,
                body="INTERNAL_ONLY_SECRET: customer misconfigured SHA1 fallback.",
                is_internal=True,
                created_at=now - timedelta(hours=12),
            ),
        ]
    )
    db_session.commit()

    # Now Company A suggestion matches comp_a_resolved, strips PII/URL/ticket-ref, excludes internal note & Company B!
    matched_resp = api_client.post(
        f"/api/v1/ai/tickets/{ticket_a_id}/reply-suggestion",
        headers=_auth_header(actors["agent_primary"]),
        json={"include_latest_customer_comment": True},
    )
    assert matched_resp.status_code == 200
    body = matched_resp.json()
    assert body["source"] == "tfidf_similarity"
    assert body["is_draft_only"] is True
    assert len(body["similar_tickets"]) == 1
    assert body["similar_tickets"][0]["ticket_id"] == comp_a_resolved.id
    assert body["similar_tickets"][0]["similarity_score"] >= 0.20

    draft = body["draft_body"]
    excerpt = body["similar_tickets"][0]["resolution_reply_excerpt"]
    ref_title = body["similar_tickets"][0]["title"]
    for combined_text in (draft, excerpt, ref_title):
        assert "INTERNAL_ONLY_SECRET" not in combined_text
        assert "Company B" not in combined_text
        assert "Alice Smith" not in combined_text
        assert "Agent Bob" not in combined_text
        assert "alice.smith@alpha-reply.example" not in combined_text
        assert "AKIAIOSFODNN7EXAMPLE" not in combined_text
        assert "alpha.internal.example" not in combined_text
        assert "771" not in combined_text
    assert "Re-upload the active X.509 certificate" in draft
    assert "Re-upload the active X.509 certificate" in excerpt
    assert "SAML SSO login failing" in ref_title


def test_draft_only_non_mutation_and_staff_edit_post_workflow(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """GET/POST reply-suggestion must never mutate DB or auto-send; staff edit & post via /comments."""
    actors = _seed_two_company_actors(db_session)
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["cust_a"]),
        json={
            "title": "Unable to generate billing PDF",
            "description": "Clicking export invoice returns a blank page.",
            "category": "Billing",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    before_ticket = db_session.get(Ticket, ticket_id)
    assert before_ticket is not None
    orig_version = before_ticket.version
    orig_status = before_ticket.status
    comment_count_before = db_session.scalar(
        select(func.count()).select_from(TicketComment).where(TicketComment.ticket_id == ticket_id)
    )
    notif_count_before = db_session.scalar(
        select(func.count()).select_from(Notification).where(Notification.ticket_id == ticket_id)
    )
    hist_count_before = db_session.scalar(
        select(func.count())
        .select_from(TicketStatusHistory)
        .where(TicketStatusHistory.ticket_id == ticket_id)
    )

    # Call both GET and POST multiple times
    g = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
        headers=_auth_header(actors["agent_primary"]),
    )
    p = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
        headers=_auth_header(actors["lead"]),
        json={"include_latest_customer_comment": False},
    )
    assert g.status_code == 200
    assert p.status_code == 200
    assert p.json()["analyzed_query_source"] == "ticket_body"

    db_session.expire_all()
    after_ticket = db_session.get(Ticket, ticket_id)
    assert after_ticket is not None
    assert after_ticket.version == orig_version
    assert after_ticket.status == orig_status
    assert after_ticket.first_responded_at is None
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(TicketComment)
            .where(TicketComment.ticket_id == ticket_id)
        )
        == comment_count_before
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(Notification)
            .where(Notification.ticket_id == ticket_id)
        )
        == notif_count_before
    )
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(TicketStatusHistory)
            .where(TicketStatusHistory.ticket_id == ticket_id)
        )
        == hist_count_before
    )

    # Staff edits the draft and explicitly submits via /comments
    edited_reply = f"{p.json()['draft_body']}\n\nWe regenerated your invoice link manually."
    post_comment = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(actors["agent_primary"]),
        json={"body": edited_reply, "is_internal": False},
    )
    assert post_comment.status_code == 201
    db_session.expire_all()
    posted_ticket = db_session.get(Ticket, ticket_id)
    assert posted_ticket is not None
    assert posted_ticket.first_responded_at is not None


def test_disabled_ai_and_runtime_error_fallback_gracefully(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Disabled feature toggle and unexpected runtime errors must still return safe 200 fallback drafts."""
    actors = _seed_two_company_actors(db_session)
    create_resp = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(actors["cust_a"]),
        json={
            "title": "Dashboard widgets fail to load",
            "description": "Reports spinner hangs forever on Chrome.",
            "category": "Bug",
            "priority": "Medium",
        },
    )
    assert create_resp.status_code == 201
    ticket_id = create_resp.json()["id"]

    _patch_reply_api_settings(monkeypatch, AI_REPLY_SUGGESTIONS_ENABLED=False)
    disabled_resp = api_client.get(
        f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
        headers=_auth_header(actors["lead"]),
    )
    assert disabled_resp.status_code == 200
    assert disabled_resp.json()["source"] == "fallback_template"
    assert disabled_resp.json()["fallback_reason"] == "ai_reply_disabled"

    _patch_reply_api_settings(monkeypatch, AI_REPLY_SUGGESTIONS_ENABLED=True)

    class _RaisingReplyService:
        def suggest_reply(self, **kwargs: object) -> object:
            raise RuntimeError("Simulated reply failure")

    monkeypatch.setattr(
        "app.services.ticket_service.get_reply_ai_service",
        lambda: _RaisingReplyService(),
    )
    err_resp = api_client.post(
        f"/api/v1/ai/tickets/{ticket_id}/reply-suggestion",
        headers=_auth_header(actors["lead"]),
    )
    assert err_resp.status_code == 200
    assert err_resp.json()["source"] == "fallback_template"
    assert err_resp.json()["fallback_reason"] == "service_error"
