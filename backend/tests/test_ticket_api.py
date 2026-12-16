"""API integration and privacy tests for Stage 4.4 Ticket & Contact History endpoints."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import (
    AiClassificationSource,
    Company,
    SentimentLabel,
    TicketCategory,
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

TEST_SECRET_KEY = "ticket-api-jwt-secret-key-at-least-48-chars-001"
TEST_INVITATION_PEPPER = "ticket-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"

STAFF_ONLY_TICKET_KEYS = {
    "sla_policy_id",
    "first_response_breached_at",
    "resolution_breached_at",
    "first_response_breach_notified_at",
    "resolution_breach_notified_at",
    "escalated_at",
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


def _patch_ticket_api_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolate settings across security, auth_service, and main without reading .env."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    return cfg


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to rollback-isolated nectardesk_test_db session."""
    _patch_ticket_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_header(user: User) -> dict[str, str]:
    """Build a Bearer authorization header for a persisted test user."""
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        company_id=user.company_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_api_actors(db: Session) -> dict:
    """Seed two companies, contacts, customers, agents, lead, and admin."""
    co_a = Company(name="API Alpha Corp", domain="apialpha.com", is_active=True)
    co_b = Company(name="API Beta Corp", domain="apibeta.com", is_active=True)
    db.add_all([co_a, co_b])
    db.flush()

    pw_hash = hash_password("TicketApi!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="API Customer Alpha",
        email="cust-a@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="API Customer Beta",
        email="cust-b@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_a = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Alpha Contact",
        email="cust-a@ticketapi.com",
    )
    contact_b = contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Beta Contact",
        email="cust-b@ticketapi.com",
    )
    agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="API Agent 1",
        email="agent1@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_unavail = user_repository.create(
        db,
        company_id=None,
        full_name="API Unavailable Agent",
        email="agent-unavail@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="API Team Lead",
        email="lead@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="API Admin",
        email="admin@ticketapi.com",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_available_for_assignment=False,
    )
    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()

    return {
        "co_a": co_a,
        "co_b": co_b,
        "cust_a": cust_a,
        "cust_b": cust_b,
        "contact_a": contact_a,
        "contact_b": contact_b,
        "agent_1": agent_1,
        "agent_unavail": agent_unavail,
        "lead": lead,
        "admin": admin,
    }


def test_ticket_api_unauthenticated_and_four_role_rbac_matrix(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify 401 unauthenticated rejection and 4-role RBAC across all 10 Stage 4.4 endpoints."""
    fx = _seed_api_actors(db_session)

    # Create one ticket owned by Alpha (assigned to agent_1) via Lead
    res_seed = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["lead"]),
        json={
            "title": "RBAC Baseline Ticket",
            "description": "Created by Team Lead for RBAC matrix.",
            "category": TicketCategory.TECHNICAL.value,
            "priority": TicketPriority.HIGH.value,
            "contact_id": fx["contact_a"].id,
        },
    )
    assert res_seed.status_code == 201
    ticket_id = res_seed.json()["id"]

    # Unauthenticated calls must return 401
    for method, path, payload in (
        ("POST", "/api/v1/tickets", {"title": "x", "description": "valid desc", "category": "General", "priority": "Low"}),
        ("GET", "/api/v1/tickets", None),
        ("GET", f"/api/v1/tickets/{ticket_id}", None),
        ("PATCH", f"/api/v1/tickets/{ticket_id}", {"version": 1, "title": "Updated"}),
        ("POST", f"/api/v1/tickets/{ticket_id}/status", {"version": 1, "status": "In Progress"}),
        ("POST", f"/api/v1/tickets/{ticket_id}/reopen", {"version": 1}),
        ("POST", f"/api/v1/tickets/{ticket_id}/assign", {"version": 1, "assigned_to_id": fx["agent_unavail"].id}),
        ("POST", f"/api/v1/tickets/{ticket_id}/comments", {"body": "Hi"}),
        ("GET", f"/api/v1/tickets/{ticket_id}/comments", None),
        ("GET", f"/api/v1/contacts/{fx['contact_a'].id}/tickets", None),
    ):
        r = api_client.request(method, path, json=payload)
        assert r.status_code == 401, f"Expected 401 for {method} {path}, got {r.status_code}"

    # Support Agent blocked from POST /tickets and POST /assign -> 403
    r_agent_create = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["agent_1"]),
        json={
            "title": "Agent Create Attempt",
            "description": "Should be forbidden for Support Agent.",
            "category": "General",
            "priority": "Low",
            "contact_id": fx["contact_a"].id,
        },
    )
    assert r_agent_create.status_code == 403

    r_agent_assign = api_client.post(
        f"/api/v1/tickets/{ticket_id}/assign",
        headers=_auth_header(fx["agent_1"]),
        json={"version": 1, "assigned_to_id": fx["agent_unavail"].id},
    )
    assert r_agent_assign.status_code == 403

    # Customer blocked from PATCH /tickets/{id}, POST /status, POST /assign, and GET /contacts/{id}/tickets -> 403
    for method, path, body in (
        ("PATCH", f"/api/v1/tickets/{ticket_id}", {"version": 1, "title": "Cust edit"}),
        ("POST", f"/api/v1/tickets/{ticket_id}/status", {"version": 1, "status": "In Progress"}),
        ("POST", f"/api/v1/tickets/{ticket_id}/assign", {"version": 1, "assigned_to_id": fx["agent_unavail"].id}),
        ("GET", f"/api/v1/contacts/{fx['contact_a'].id}/tickets", None),
    ):
        r_cust = api_client.request(
            method, path, headers=_auth_header(fx["cust_a"]), json=body
        )
        assert r_cust.status_code == 403, f"Expected 403 for Customer {method} {path}"

    # Customer cannot pass company_id or contact_id on POST /tickets -> 403
    r_cust_override = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["cust_a"]),
        json={
            "title": "Override attempt",
            "description": "Trying to supply another company.",
            "category": "General",
            "priority": "Low",
            "company_id": fx["co_b"].id,
            "contact_id": fx["contact_b"].id,
        },
    )
    assert r_cust_override.status_code == 403

    # Admin can create staff-assisted ticket and access contact ticket history -> 201 / 200
    r_admin_create = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["admin"]),
        json={
            "title": "Admin Created Ticket",
            "description": "Created by Admin for Beta contact.",
            "category": "Billing",
            "priority": "Medium",
            "contact_id": fx["contact_b"].id,
        },
    )
    assert r_admin_create.status_code == 201
    assert api_client.get(
        f"/api/v1/contacts/{fx['contact_a'].id}/tickets",
        headers=_auth_header(fx["admin"]),
    ).status_code == 200


def test_ticket_api_company_and_agent_isolation_plus_contact_history_option_a(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify cross-company blocks, unassigned agent blocks, and Contact History Option A."""
    fx = _seed_api_actors(db_session)

    # Ticket 1 created by Customer A -> assigned to agent_1
    r1 = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["cust_a"]),
        json={
            "title": "Alpha Ticket One",
            "description": "Owned by Company A, assigned to agent_1.",
            "category": "Bug",
            "priority": "High",
        },
    )
    assert r1.status_code == 201
    t1_id = r1.json()["id"]

    # Ticket 2 created by Lead for Contact A, then manually reassigned to agent_unavail
    r2 = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["lead"]),
        json={
            "title": "Alpha Ticket Two",
            "description": "Same Contact A, will be assigned to agent_unavail.",
            "category": "General",
            "priority": "Low",
            "contact_id": fx["contact_a"].id,
        },
    )
    assert r2.status_code == 201
    t2_id = r2.json()["id"]
    r_assign = api_client.post(
        f"/api/v1/tickets/{t2_id}/assign",
        headers=_auth_header(fx["lead"]),
        json={"version": 1, "assigned_to_id": fx["agent_unavail"].id},
    )
    assert r_assign.status_code == 200

    # Customer B blocked from Ticket 1 detail, reopen, comment post/list, and cross-company filters
    assert api_client.get(
        f"/api/v1/tickets/{t1_id}", headers=_auth_header(fx["cust_b"])
    ).status_code == 403
    assert api_client.post(
        f"/api/v1/tickets/{t1_id}/reopen",
        headers=_auth_header(fx["cust_b"]),
        json={"version": 1},
    ).status_code == 403
    assert api_client.post(
        f"/api/v1/tickets/{t1_id}/comments",
        headers=_auth_header(fx["cust_b"]),
        json={"body": "Cross-tenant comment"},
    ).status_code == 403
    assert api_client.get(
        f"/api/v1/tickets/{t1_id}/comments", headers=_auth_header(fx["cust_b"])
    ).status_code == 403
    assert api_client.get(
        f"/api/v1/tickets?company_id={fx['co_a'].id}",
        headers=_auth_header(fx["cust_b"]),
    ).status_code == 403
    assert api_client.get(
        "/api/v1/tickets?sla_breached=true",
        headers=_auth_header(fx["cust_b"]),
    ).status_code == 403

    # Option A: agent_1 CAN see BOTH Contact A tickets in contact ticket history summaries
    hist_res = api_client.get(
        f"/api/v1/contacts/{fx['contact_a'].id}/tickets",
        headers=_auth_header(fx["agent_1"]),
    )
    assert hist_res.status_code == 200
    hist_body = hist_res.json()
    assert hist_body["total"] == 2
    assert {item["id"] for item in hist_body["items"]} == {t1_id, t2_id}

    # Missing contact returns 404
    assert api_client.get(
        "/api/v1/contacts/99999999/tickets",
        headers=_auth_header(fx["lead"]),
    ).status_code == 404

    # Yet agent_1 CANNOT view detail, update, transition, reopen, or comment on Ticket 2 (assigned to agent_unavail)
    for method, path, body in (
        ("GET", f"/api/v1/tickets/{t2_id}", None),
        ("PATCH", f"/api/v1/tickets/{t2_id}", {"version": 2, "title": "Nope"}),
        ("POST", f"/api/v1/tickets/{t2_id}/status", {"version": 2, "status": "In Progress"}),
        ("POST", f"/api/v1/tickets/{t2_id}/reopen", {"version": 2}),
        ("POST", f"/api/v1/tickets/{t2_id}/comments", {"body": "Nope"}),
        ("GET", f"/api/v1/tickets/{t2_id}/comments", None),
    ):
        r_unassigned = api_client.request(
            method, path, headers=_auth_header(fx["agent_1"]), json=body
        )
        assert r_unassigned.status_code == 403, f"Expected 403 for unassigned agent {method} {path}"

    # Support Agent listing scoped to own assigned tickets only; unassigned_only rejected -> 403
    agent1_list = api_client.get("/api/v1/tickets", headers=_auth_header(fx["agent_1"]))
    assert agent1_list.status_code == 200
    assert [item["id"] for item in agent1_list.json()["items"]] == [t1_id]
    assert api_client.get(
        "/api/v1/tickets?unassigned_only=true",
        headers=_auth_header(fx["agent_1"]),
    ).status_code == 403


def test_ticket_api_customer_vs_staff_response_privacy(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify live HTTP JSON hides staff/AI/SLA/email/internal notes from Customers and exposes to Staff."""
    fx = _seed_api_actors(db_session)

    r_create = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["cust_a"]),
        json={
            "title": "Privacy Verification Ticket",
            "description": "Confirm staff-only JSON keys never leak to Customer.",
            "category": "Billing",
            "priority": "Urgent",
        },
    )
    assert r_create.status_code == 201
    create_json = r_create.json()
    ticket_id = create_json["id"]
    assert STAFF_ONLY_TICKET_KEYS.isdisjoint(set(create_json.keys()))
    assert "email" not in create_json["contact"]

    # Populate all AI, sentiment, urgency, breach, notification, and escalation ORM fields
    now = datetime.now(UTC)
    orm_t = ticket_repository.get_by_id(db_session, ticket_id, populate_existing=True)
    assert orm_t is not None
    orm_t.first_response_breached_at = now
    orm_t.resolution_breached_at = now
    orm_t.first_response_breach_notified_at = now
    orm_t.resolution_breach_notified_at = now
    orm_t.escalated_at = now
    orm_t.ai_predicted_category = TicketCategory.BILLING.value
    orm_t.ai_predicted_priority = TicketPriority.URGENT.value
    orm_t.ai_category_confidence = 0.91
    orm_t.ai_priority_confidence = 0.88
    orm_t.ai_classification_source = AiClassificationSource.ML_MODEL.value
    orm_t.ai_sentiment_label = SentimentLabel.ANGRY.value
    orm_t.ai_sentiment_score = -0.75
    orm_t.is_urgent_or_angry = True
    orm_t.ai_category_reviewed = True
    orm_t.ai_priority_reviewed = False
    orm_t.ai_category_overridden = False
    orm_t.ai_priority_overridden = True
    db_session.commit()

    # Post one public staff comment and one private internal note
    r_pub = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(fx["agent_1"]),
        json={"body": "Public customer update", "is_internal": False},
    )
    assert r_pub.status_code == 201
    r_priv = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(fx["agent_1"]),
        json={"body": "Secret internal triage note", "is_internal": True},
    )
    assert r_priv.status_code == 201
    assert r_priv.json()["is_internal"] is True

    # Customer attempts to post internal note -> 403
    r_cust_internal = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(fx["cust_a"]),
        json={"body": "Attempted internal note", "is_internal": True},
    )
    assert r_cust_internal.status_code == 403

    # Customer list, detail, and comment list JSON strictly omit staff-only keys, email, and internal notes
    r_cust_list = api_client.get("/api/v1/tickets", headers=_auth_header(fx["cust_a"]))
    assert r_cust_list.status_code == 200
    cust_summary = r_cust_list.json()["items"][0]
    assert STAFF_ONLY_TICKET_KEYS.isdisjoint(set(cust_summary.keys()))
    assert "email" not in cust_summary["contact"]

    r_cust_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}", headers=_auth_header(fx["cust_a"])
    )
    assert r_cust_detail.status_code == 200
    cust_detail = r_cust_detail.json()
    assert STAFF_ONLY_TICKET_KEYS.isdisjoint(set(cust_detail.keys()))
    assert "email" not in cust_detail["contact"]

    r_cust_comments = api_client.get(
        f"/api/v1/tickets/{ticket_id}/comments", headers=_auth_header(fx["cust_a"])
    )
    assert r_cust_comments.status_code == 200
    cust_comments_json = r_cust_comments.json()
    assert cust_comments_json["total"] == 1
    assert cust_comments_json["items"][0]["body"] == "Public customer update"
    assert cust_comments_json["items"][0]["is_internal"] is False

    # Staff list, detail, and comment list JSON expose authorized staff fields & internal notes
    r_staff_list = api_client.get("/api/v1/tickets", headers=_auth_header(fx["lead"]))
    assert r_staff_list.status_code == 200
    staff_summary = r_staff_list.json()["items"][0]
    assert staff_summary["is_urgent_or_angry"] is True
    assert staff_summary["escalated_at"] is not None
    assert staff_summary["contact"]["email"] == fx["contact_a"].email

    r_staff_detail = api_client.get(
        f"/api/v1/tickets/{ticket_id}", headers=_auth_header(fx["lead"])
    )
    assert r_staff_detail.status_code == 200
    staff_detail = r_staff_detail.json()
    assert STAFF_ONLY_TICKET_KEYS.issubset(set(staff_detail.keys()))
    assert staff_detail["ai_sentiment_label"] == "Angry"
    assert staff_detail["contact"]["email"] == fx["contact_a"].email

    r_staff_comments = api_client.get(
        f"/api/v1/tickets/{ticket_id}/comments", headers=_auth_header(fx["lead"])
    )
    assert r_staff_comments.status_code == 200
    assert r_staff_comments.json()["total"] == 2
    assert any(c["is_internal"] is True for c in r_staff_comments.json()["items"])

    # Also verify Customer POST /reopen response omits staff keys & contact.email
    r_res = api_client.post(
        f"/api/v1/tickets/{ticket_id}/status",
        headers=_auth_header(fx["lead"]),
        json={"version": 2, "status": "Resolved"},
    )
    assert r_res.status_code == 200
    r_reopen = api_client.post(
        f"/api/v1/tickets/{ticket_id}/reopen",
        headers=_auth_header(fx["cust_a"]),
        json={"version": 3, "reason": "Still happening"},
    )
    assert r_reopen.status_code == 200
    reopen_json = r_reopen.json()
    assert STAFF_ONLY_TICKET_KEYS.isdisjoint(set(reopen_json.keys()))
    assert "email" not in reopen_json["contact"]


def test_ticket_api_lifecycle_concurrency_and_error_envelopes(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify full HTTP workflow, 409 OCC, 422 business/validation errors, and lazy auto-close."""
    fx = _seed_api_actors(db_session)

    # Strict request validation: extra fields and strict version rejection -> 422 VALIDATION_ERROR
    r_extra = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["cust_a"]),
        json={
            "title": "Extra field rejected",
            "description": "Cannot supply status.",
            "category": "General",
            "priority": "Low",
            "status": "Closed",
        },
    )
    assert r_extra.status_code == 422
    assert r_extra.json()["error"]["code"] == "VALIDATION_ERROR"

    # Create ticket -> v1 (Open, assigned to agent_1)
    r_create = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(fx["cust_a"]),
        json={
            "title": "API Workflow Ticket",
            "description": "End-to-end API lifecycle test.",
            "category": "Technical",
            "priority": "High",
        },
    )
    assert r_create.status_code == 201
    tid = r_create.json()["id"]

    # Strict version rejects bool True / str "1" -> 422 VALIDATION_ERROR
    for bad_ver in (True, "1", 0):
        r_bad_ver = api_client.patch(
            f"/api/v1/tickets/{tid}",
            headers=_auth_header(fx["lead"]),
            json={"version": bad_ver, "title": "Bad version type"},
        )
        assert r_bad_ver.status_code == 422
        assert r_bad_ver.json()["error"]["code"] == "VALIDATION_ERROR"

    # Team Lead assigns to unavailable active Support Agent -> v2
    r_assign = api_client.post(
        f"/api/v1/tickets/{tid}/assign",
        headers=_auth_header(fx["lead"]),
        json={"version": 1, "assigned_to_id": fx["agent_unavail"].id},
    )
    assert r_assign.status_code == 200
    assert r_assign.json()["version"] == 2
    assert r_assign.json()["assigned_to_id"] == fx["agent_unavail"].id

    # Reassigning to same agent -> 422 ALREADY_ASSIGNED
    r_same = api_client.post(
        f"/api/v1/tickets/{tid}/assign",
        headers=_auth_header(fx["lead"]),
        json={"version": 2, "assigned_to_id": fx["agent_unavail"].id},
    )
    assert r_same.status_code == 422
    assert r_same.json()["error"]["code"] == "ALREADY_ASSIGNED"

    # Stale version PATCH -> 409 STALE_VERSION
    r_stale = api_client.patch(
        f"/api/v1/tickets/{tid}",
        headers=_auth_header(fx["lead"]),
        json={"version": 1, "title": "Stale update"},
    )
    assert r_stale.status_code == 409
    assert r_stale.json()["error"]["code"] == "STALE_VERSION"

    # Valid PATCH priority change -> v3
    r_patch = api_client.patch(
        f"/api/v1/tickets/{tid}",
        headers=_auth_header(fx["agent_unavail"]),
        json={"version": 2, "priority": "Urgent"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["version"] == 3
    assert r_patch.json()["first_response_target_minutes"] == 60

    # Waiting on Customer -> Customer public reply resumes to In Progress -> v5
    r_wait = api_client.post(
        f"/api/v1/tickets/{tid}/status",
        headers=_auth_header(fx["agent_unavail"]),
        json={"version": 3, "status": "Waiting on Customer"},
    )
    assert r_wait.status_code == 200
    assert r_wait.json()["version"] == 4
    assert r_wait.json()["sla_paused_at"] is not None

    r_cust_reply = api_client.post(
        f"/api/v1/tickets/{tid}/comments",
        headers=_auth_header(fx["cust_a"]),
        json={"body": "Here are the logs you asked for."},
    )
    assert r_cust_reply.status_code == 201

    r_after_reply = api_client.get(
        f"/api/v1/tickets/{tid}", headers=_auth_header(fx["lead"])
    )
    assert r_after_reply.status_code == 200
    assert r_after_reply.json()["status"] == "In Progress"
    assert r_after_reply.json()["version"] == 5

    # Resolve -> v6; Customer comment on Resolved requires reopen -> 422 TICKET_RESOLVED_REOPEN_REQUIRED
    r_resolve = api_client.post(
        f"/api/v1/tickets/{tid}/status",
        headers=_auth_header(fx["agent_unavail"]),
        json={"version": 5, "status": "Resolved"},
    )
    assert r_resolve.status_code == 200
    assert r_resolve.json()["version"] == 6

    r_res_cmt = api_client.post(
        f"/api/v1/tickets/{tid}/comments",
        headers=_auth_header(fx["cust_a"]),
        json={"body": "Comment without reopening"},
    )
    assert r_res_cmt.status_code == 422
    assert r_res_cmt.json()["error"]["code"] == "TICKET_RESOLVED_REOPEN_REQUIRED"

    # Backdate resolved_at > 7 days -> POST /reopen returns 422 REOPEN_WINDOW_EXPIRED & persists Closed
    orm_t = ticket_repository.get_by_id(db_session, tid, populate_existing=True)
    assert orm_t is not None
    orm_t.resolved_at = datetime.now(UTC) - timedelta(days=8)
    db_session.commit()

    r_expired_reopen = api_client.post(
        f"/api/v1/tickets/{tid}/reopen",
        headers=_auth_header(fx["cust_a"]),
        json={"version": 6, "reason": "Expired attempt"},
    )
    assert r_expired_reopen.status_code == 422
    assert r_expired_reopen.json()["error"]["code"] == "REOPEN_WINDOW_EXPIRED"

    r_closed_detail = api_client.get(
        f"/api/v1/tickets/{tid}", headers=_auth_header(fx["cust_a"])
    )
    assert r_closed_detail.status_code == 200
    assert r_closed_detail.json()["status"] == "Closed"
    assert r_closed_detail.json()["version"] == 7


def test_ticket_api_openapi_documents_stage_4_4_only(api_client: TestClient) -> None:
    """Verify OpenAPI exposes all Stage 4.4 routes with Bearer auth and excludes Module 5."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    schema = res.json()
    paths = schema["paths"]

    expected = {
        "/api/v1/tickets": {"get", "post"},
        "/api/v1/tickets/{ticket_id}": {"get", "patch"},
        "/api/v1/tickets/{ticket_id}/status": {"post"},
        "/api/v1/tickets/{ticket_id}/reopen": {"post"},
        "/api/v1/tickets/{ticket_id}/assign": {"post"},
        "/api/v1/tickets/{ticket_id}/comments": {"get", "post"},
        "/api/v1/contacts/{contact_id}/tickets": {"get"},
    }
    for route_path, methods in expected.items():
        assert route_path in paths, f"Missing OpenAPI path: {route_path}"
        assert methods.issubset(set(paths[route_path].keys()))
        for method in methods:
            assert paths[route_path][method].get("security")

    assert "HTTPBearer" in schema["components"]["securitySchemes"]
    for module5_path in (
        "/api/v1/sla-policies",
        "/api/v1/notifications",
        "/api/v1/dashboard",
        "/api/v1/ai",
    ):
        assert module5_path not in paths
