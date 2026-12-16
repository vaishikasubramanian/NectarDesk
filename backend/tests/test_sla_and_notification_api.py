"""HTTP integration, RBAC, and privacy tests for Checkpoint 5.3 SLA Policy & Notification APIs."""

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
    Company,
    NotificationEventType,
    TicketPriority,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    notification_repository,
    round_robin_repository,
    ticket_repository,
    user_repository,
)
from app.services import sla_service

TEST_SECRET_KEY = "cp53-sla-notif-api-jwt-secret-key-at-least-48-1"
TEST_INVITATION_PEPPER = "cp53-sla-notif-api-pepper-secret-at-least-48-1"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_api_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolate settings across security, auth, and main with background scheduler disabled."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        ENABLE_BACKGROUND_SCHEDULER=False,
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
    _patch_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            assert getattr(app.state, "scheduler", None) is None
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


def _seed_api_users(db: Session) -> dict[str, User]:
    """Seed two companies, customers, active assigned/other agents, lead, and admin."""
    co_a = Company(name="CP53 Alpha Corp", domain="cp53alpha.com", is_active=True)
    co_b = Company(name="CP53 Beta Corp", domain="cp53beta.com", is_active=True)
    db.add_all([co_a, co_b])
    db.flush()

    pw_hash = hash_password("Cp53Api!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="CP53 Customer Alpha",
        email="cust-a@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="CP53 Customer Beta",
        email="cust-b@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Alpha Contact",
        email="cust-a@cp53api.com",
    )
    contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Beta Contact",
        email="cust-b@cp53api.com",
    )
    agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="CP53 Agent 1",
        email="agent1@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_2 = user_repository.create(
        db,
        company_id=None,
        full_name="CP53 Agent 2",
        email="agent2@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="CP53 Team Lead",
        email="lead@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_active=True,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="CP53 Admin",
        email="admin@cp53api.com",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )
    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()

    return {
        "cust_a": cust_a,
        "cust_b": cust_b,
        "agent_1": agent_1,
        "agent_2": agent_2,
        "lead": lead,
        "admin": admin,
    }


def test_sla_policies_api_rbac_validation_and_snapshot_preservation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify SLA policy HTTP RBAC, Admin updates, validation, and ticket snapshot isolation."""
    users = _seed_api_users(db_session)

    # 1. Unauthenticated access rejected -> 401 with WWW-Authenticate: Bearer
    r_unauth_get = api_client.get("/api/v1/sla-policies")
    assert r_unauth_get.status_code == 401
    assert r_unauth_get.headers.get("www-authenticate") == "Bearer"
    r_unauth_patch = api_client.patch(
        "/api/v1/sla-policies/High",
        json={"first_response_minutes": 120},
    )
    assert r_unauth_patch.status_code == 401
    assert r_unauth_patch.headers.get("www-authenticate") == "Bearer"

    # 2. GET /sla-policies: Support Agent, Team Lead, Admin -> 200; Customer -> 403
    for staff_key in ("agent_1", "lead", "admin"):
        res = api_client.get(
            "/api/v1/sla-policies",
            headers=_auth_header(users[staff_key]),
        )
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 4
        assert {item["priority"] for item in data} == {"Urgent", "High", "Medium", "Low"}

    r_cust_get = api_client.get(
        "/api/v1/sla-policies",
        headers=_auth_header(users["cust_a"]),
    )
    assert r_cust_get.status_code == 403
    assert r_cust_get.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    # 3. PATCH /sla-policies/{priority}: Customer, Support Agent, Team Lead -> 403
    for non_admin in ("cust_a", "agent_1", "lead"):
        r_forbid = api_client.patch(
            "/api/v1/sla-policies/High",
            headers=_auth_header(users[non_admin]),
            json={"first_response_minutes": 120, "resolution_minutes": 720},
        )
        assert r_forbid.status_code == 403
        assert r_forbid.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    # 4. Create High-priority ticket BEFORE policy edit -> snapshots default 240 / 1440
    r_pre_ticket = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(users["cust_a"]),
        json={
            "title": "Before SLA API Update",
            "description": "Should keep default High SLA snapshot.",
            "category": "Technical",
            "priority": "High",
        },
    )
    assert r_pre_ticket.status_code == 201
    pre_ticket = r_pre_ticket.json()
    assert pre_ticket["first_response_target_minutes"] == 240
    assert pre_ticket["resolution_target_minutes"] == 1440
    pre_fr_due = pre_ticket["first_response_due_at"]
    pre_res_due = pre_ticket["resolution_due_at"]

    # 5. Request & business validation errors -> 422
    for invalid_body in (
        {},
        {"first_response_minutes": None},
        {"first_response_minutes": 0},
        {"first_response_minutes": True},
        {"first_response_minutes": 60, "resolution_minutes": 30},
        {"first_response_minutes": 60, "unexpected": 1},
    ):
        r_bad = api_client.patch(
            "/api/v1/sla-policies/High",
            headers=_auth_header(users["admin"]),
            json=invalid_body,
        )
        assert r_bad.status_code == 422
        assert r_bad.json()["error"]["code"] == "VALIDATION_ERROR"

    assert (
        api_client.patch(
            "/api/v1/sla-policies/Critical",
            headers=_auth_header(users["admin"]),
            json={"first_response_minutes": 60},
        ).status_code
        == 422
    )

    # Single-field PATCH violating existing DB first_response_minutes (240) -> 422 INVALID_SLA_TARGETS
    r_cross_bad = api_client.patch(
        "/api/v1/sla-policies/High",
        headers=_auth_header(users["admin"]),
        json={"resolution_minutes": 180},
    )
    assert r_cross_bad.status_code == 422
    assert r_cross_bad.json()["error"]["code"] == "INVALID_SLA_TARGETS"

    # 6. Admin valid PATCH -> updates targets & updated_by_user_id; existing ticket snapshot unchanged
    r_ok = api_client.patch(
        "/api/v1/sla-policies/High",
        headers=_auth_header(users["admin"]),
        json={"first_response_minutes": 90, "resolution_minutes": 600},
    )
    assert r_ok.status_code == 200
    updated_policy = r_ok.json()
    assert updated_policy["priority"] == "High"
    assert updated_policy["first_response_minutes"] == 90
    assert updated_policy["resolution_minutes"] == 600
    assert updated_policy["updated_by_user_id"] == users["admin"].id
    assert updated_policy["updated_by_user"]["id"] == users["admin"].id

    r_pre_after = api_client.get(
        f"/api/v1/tickets/{pre_ticket['id']}",
        headers=_auth_header(users["cust_a"]),
    )
    assert r_pre_after.status_code == 200
    assert r_pre_after.json()["first_response_target_minutes"] == 240
    assert r_pre_after.json()["resolution_target_minutes"] == 1440
    assert r_pre_after.json()["first_response_due_at"] == pre_fr_due
    assert r_pre_after.json()["resolution_due_at"] == pre_res_due

    # New ticket after policy edit uses updated 90 / 600 targets
    r_post_ticket = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(users["cust_a"]),
        json={
            "title": "After SLA API Update",
            "description": "Should snapshot updated High SLA targets.",
            "category": "Technical",
            "priority": "High",
        },
    )
    assert r_post_ticket.status_code == 201
    assert r_post_ticket.json()["first_response_target_minutes"] == 90
    assert r_post_ticket.json()["resolution_target_minutes"] == 600


def test_notifications_api_ownership_privacy_counts_and_mark_read(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify strict notification ownership for all 4 roles, unread counts, filtering, and idempotency."""
    users = _seed_api_users(db_session)

    # 1. Unauthenticated access rejected -> 401
    assert api_client.get("/api/v1/notifications").status_code == 401
    assert api_client.get("/api/v1/notifications/unread-count").status_code == 401
    assert api_client.post("/api/v1/notifications/1/read").status_code == 401
    assert api_client.post("/api/v1/notifications/read-all").status_code == 401

    # 2. Ticket creation generates NEW_TICKET for lead and TICKET_ASSIGNED for agent_1
    r_ticket = api_client.post(
        "/api/v1/tickets",
        headers=_auth_header(users["cust_a"]),
        json={
            "title": "Notification API Ticket",
            "description": "Generates notifications across roles.",
            "category": "Bug",
            "priority": "Urgent",
        },
    )
    assert r_ticket.status_code == 201
    ticket_id = r_ticket.json()["id"]

    # Staff public reply generates TICKET_REPLY for cust_a
    r_reply = api_client.post(
        f"/api/v1/tickets/{ticket_id}/comments",
        headers=_auth_header(users["agent_1"]),
        json={"body": "Investigating your urgent ticket now.", "is_internal": False},
    )
    assert r_reply.status_code == 201

    # Overdue SLA sweep generates SLA_FIRST_RESPONSE_BREACH for lead and agent_1
    orm_t = ticket_repository.get_by_id(db_session, ticket_id, populate_existing=True)
    assert orm_t is not None
    orm_t.first_responded_at = None
    orm_t.first_response_due_at = datetime.now(UTC) - timedelta(minutes=30)
    db_session.commit()
    sweep_res = sla_service.sweep_overdue_sla_breaches(
        db_session, now=datetime.now(UTC)
    )
    assert sweep_res.first_response_breaches == 1

    # Seed one extra notification for cust_b and one for admin to test strict per-user isolation
    n_cust_b = notification_repository.create(
        db_session,
        recipient_user_id=users["cust_b"].id,
        ticket_id=ticket_id,
        event_type=NotificationEventType.TICKET_REPLY,
        title="Beta private notification",
        message="Only Customer Beta should ever see this.",
    )
    n_admin = notification_repository.create(
        db_session,
        recipient_user_id=users["admin"].id,
        ticket_id=ticket_id,
        event_type=NotificationEventType.TICKET_ASSIGNED,
        title="Admin personal notification",
        message="Only Admin should see this notification.",
    )
    db_session.commit()

    # 3. Verify unread counts & scoped listing across all 4 roles
    # lead: NEW_TICKET + SLA_FIRST_RESPONSE_BREACH = 2
    # agent_1: TICKET_ASSIGNED + SLA_FIRST_RESPONSE_BREACH = 2
    # cust_a: TICKET_REPLY = 1
    # cust_b: 1, admin: 1, agent_2: 0
    expected_counts = {
        "lead": 2,
        "agent_1": 2,
        "cust_a": 1,
        "cust_b": 1,
        "admin": 1,
        "agent_2": 0,
    }
    for key, count in expected_counts.items():
        r_cnt = api_client.get(
            "/api/v1/notifications/unread-count",
            headers=_auth_header(users[key]),
        )
        assert r_cnt.status_code == 200
        assert r_cnt.json() == {"unread_count": count}

    r_lead_list = api_client.get(
        "/api/v1/notifications",
        headers=_auth_header(users["lead"]),
    )
    assert r_lead_list.status_code == 200
    lead_data = r_lead_list.json()
    assert lead_data["total"] == 2
    assert {item["event_type"] for item in lead_data["items"]} == {
        "new_ticket",
        "sla_first_response_breach",
    }
    assert all(item["recipient_user_id"] == users["lead"].id for item in lead_data["items"])
    assert "dedup_key" not in lead_data["items"][0]

    # Pagination works cleanly
    r_lead_p1 = api_client.get(
        "/api/v1/notifications?limit=1&offset=0",
        headers=_auth_header(users["lead"]),
    )
    r_lead_p2 = api_client.get(
        "/api/v1/notifications?limit=1&offset=1",
        headers=_auth_header(users["lead"]),
    )
    assert r_lead_p1.status_code == 200 and r_lead_p2.status_code == 200
    assert r_lead_p1.json()["items"][0]["id"] != r_lead_p2.json()["items"][0]["id"]

    lead_notif_id = lead_data["items"][0]["id"]

    # 4. Strict cross-user privacy: even Admin & Team Lead cannot mark another user's notification read
    for intruder in ("cust_a", "agent_1", "lead", "admin"):
        target_id = n_cust_b.id if intruder != "cust_b" else lead_notif_id
        r_cross = api_client.post(
            f"/api/v1/notifications/{target_id}/read",
            headers=_auth_header(users[intruder]),
        )
        assert r_cross.status_code == 403
        assert r_cross.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    assert (
        api_client.post(
            "/api/v1/notifications/99999999/read",
            headers=_auth_header(users["cust_a"]),
        ).status_code
        == 404
    )
    assert (
        api_client.post(
            "/api/v1/notifications/0/read",
            headers=_auth_header(users["cust_a"]),
        ).status_code
        == 422
    )

    # Confirm n_cust_b stayed unread after intruder attempts
    assert (
        api_client.get(
            "/api/v1/notifications/unread-count",
            headers=_auth_header(users["cust_b"]),
        ).json()["unread_count"]
        == 1
    )

    # 5. Owner marks one notification read (idempotent) + unread_only filter + mark all read
    r_mark = api_client.post(
        f"/api/v1/notifications/{lead_notif_id}/read",
        headers=_auth_header(users["lead"]),
    )
    assert r_mark.status_code == 200
    first_read_at = r_mark.json()["read_at"]
    assert r_mark.json()["is_read"] is True
    assert first_read_at is not None

    r_mark_again = api_client.post(
        f"/api/v1/notifications/{lead_notif_id}/read",
        headers=_auth_header(users["lead"]),
    )
    assert r_mark_again.status_code == 200
    assert r_mark_again.json()["read_at"] == first_read_at

    r_unread_only = api_client.get(
        "/api/v1/notifications?unread_only=true",
        headers=_auth_header(users["lead"]),
    )
    assert r_unread_only.status_code == 200
    assert r_unread_only.json()["total"] == 1
    assert r_unread_only.json()["items"][0]["id"] != lead_notif_id

    r_read_all = api_client.post(
        "/api/v1/notifications/read-all",
        headers=_auth_header(users["lead"]),
    )
    assert r_read_all.status_code == 200
    assert r_read_all.json() == {"marked_count": 1}

    r_read_all_again = api_client.post(
        "/api/v1/notifications/read-all",
        headers=_auth_header(users["lead"]),
    )
    assert r_read_all_again.status_code == 200
    assert r_read_all_again.json() == {"marked_count": 0}

    assert (
        api_client.get(
            "/api/v1/notifications/unread-count",
            headers=_auth_header(users["lead"]),
        ).json()["unread_count"]
        == 0
    )
    # Other users' unread counts remain untouched
    assert (
        api_client.get(
            "/api/v1/notifications/unread-count",
            headers=_auth_header(users["agent_1"]),
        ).json()["unread_count"]
        == 2
    )
    assert (
        api_client.get(
            "/api/v1/notifications/unread-count",
            headers=_auth_header(users["admin"]),
        ).json()["unread_count"]
        == 1
    )
    # Admin can mark their own notification read cleanly
    assert (
        api_client.post(
            f"/api/v1/notifications/{n_admin.id}/read",
            headers=_auth_header(users["admin"]),
        ).status_code
        == 200
    )


def test_sla_and_notification_openapi_routes(api_client: TestClient) -> None:
    """Verify OpenAPI documents all Checkpoint 5.3 endpoints with Bearer auth."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    paths = res.json()["paths"]

    expected = {
        "/api/v1/sla-policies": {"get"},
        "/api/v1/sla-policies/{priority}": {"patch"},
        "/api/v1/notifications": {"get"},
        "/api/v1/notifications/unread-count": {"get"},
        "/api/v1/notifications/{notification_id}/read": {"post"},
        "/api/v1/notifications/read-all": {"post"},
    }
    for route_path, methods in expected.items():
        assert route_path in paths, f"Missing OpenAPI route: {route_path}"
        assert methods.issubset(set(paths[route_path].keys()))
        for method in methods:
            assert paths[route_path][method].get("security")
