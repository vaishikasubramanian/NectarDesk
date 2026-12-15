"""End-to-end API integration and four-role RBAC tests for Module 3 Stage 3.3."""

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
from app.models import Company, CompanyInvitation, User, UserRole
from app.repositories import user_repository

TEST_SECRET_KEY = "mgmt-api-jwt-secret-key-at-least-48-characters-001"
TEST_INVITATION_PEPPER = "mgmt-api-invitation-pepper-at-least-48-characters-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_mgmt_api_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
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
    _patch_mgmt_api_settings(monkeypatch)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_header(user: User) -> dict[str, str]:
    """Issue a Bearer authorization header for a persisted test user."""
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        company_id=user.company_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_four_roles(db: Session, password: str = "MgmtApi!123") -> tuple[Company, dict[str, User]]:
    """Seed active users for all four roles against an active Company."""
    company = Company(name="RBAC Matrix Company", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password(password)
    users = {
        "customer": user_repository.create(
            db,
            company_id=company.id,
            full_name="Matrix Customer",
            email="matrix-customer@nectar.com",
            password_hash=pw_hash,
            role=UserRole.CUSTOMER,
            is_available_for_assignment=False,
        ),
        "agent": user_repository.create(
            db,
            company_id=None,
            full_name="Matrix Agent",
            email="matrix-agent@nectar.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_available_for_assignment=False,
        ),
        "lead": user_repository.create(
            db,
            company_id=None,
            full_name="Matrix Lead",
            email="matrix-lead@nectar.com",
            password_hash=pw_hash,
            role=UserRole.TEAM_LEAD,
            is_available_for_assignment=False,
        ),
        "admin": user_repository.create(
            db,
            company_id=None,
            full_name="Matrix Admin",
            email="matrix-admin@nectar.com",
            password_hash=pw_hash,
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        ),
    }
    db.commit()
    return company, users


def test_full_four_role_rbac_matrix_all_module3_endpoints(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify exact four-role RBAC and 401 enforcement for every Module 3 endpoint."""
    seed_company, users = _seed_four_roles(db_session)
    target_agent = user_repository.create(
        db_session,
        company_id=None,
        full_name="Target Agent",
        email="target-agent@nectar.com",
        password_hash=hash_password("TargetPass!1"),
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=False,
    )
    seed_inv = CompanyInvitation(
        company_id=seed_company.id,
        code_hash="0" * 64,
        label="Seeded Matrix Invite",
        max_uses=5,
        is_active=True,
    )
    db_session.add(seed_inv)
    db_session.commit()

    headers_by_role = {role: _auth_header(user) for role, user in users.items()}
    seq = 0

    def _call(method: str, path: str, *, headers: dict[str, str] | None = None, payload: dict | None = None):
        nonlocal seq
        seq += 1
        return api_client.request(method, path, headers=headers, json=payload)

    # 1. Companies RBAC
    for role in ("customer", "agent", "lead", "admin"):
        r_list = _call("GET", "/api/v1/companies", headers=headers_by_role[role])
        r_get = _call("GET", f"/api/v1/companies/{seed_company.id}", headers=headers_by_role[role])
        if role == "customer":
            assert r_list.status_code == 403
            assert r_list.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
            assert r_get.status_code == 403
        else:
            assert r_list.status_code == 200
            assert r_get.status_code == 200

        r_create = _call(
            "POST",
            "/api/v1/companies",
            headers=headers_by_role[role],
            payload={"name": f"RBAC Created Co {role} {seq}"},
        )
        r_patch = _call(
            "PATCH",
            f"/api/v1/companies/{seed_company.id}",
            headers=headers_by_role[role],
            payload={"industry": f"Tech-{role}"},
        )
        if role in ("customer", "agent"):
            assert r_create.status_code == 403
            assert r_patch.status_code == 403
        else:
            assert r_create.status_code == 201
            assert r_patch.status_code == 200

    # 2. Users RBAC (Admin-only; Team Lead must be blocked with 403)
    for role in ("customer", "agent", "lead", "admin"):
        r_u_list = _call("GET", "/api/v1/users", headers=headers_by_role[role])
        r_u_get = _call("GET", f"/api/v1/users/{target_agent.id}", headers=headers_by_role[role])
        r_u_create = _call(
            "POST",
            "/api/v1/users",
            headers=headers_by_role[role],
            payload={
                "full_name": f"Staff {role}",
                "email": f"rbac-staff-{role}-{seq}@nectar.com",
                "password": "StaffPassword!123",
                "role": "Support Agent",
            },
        )
        r_u_patch = _call(
            "PATCH",
            f"/api/v1/users/{target_agent.id}",
            headers=headers_by_role[role],
            payload={"full_name": f"Updated Target {role}"},
        )
        r_u_avail = _call(
            "PATCH",
            f"/api/v1/users/{target_agent.id}/availability",
            headers=headers_by_role[role],
            payload={"is_available_for_assignment": True},
        )
        if role == "admin":
            assert r_u_list.status_code == 200
            assert r_u_get.status_code == 200
            assert r_u_create.status_code == 201
            assert r_u_patch.status_code == 200
            assert r_u_avail.status_code == 200
        else:
            for denied in (r_u_list, r_u_get, r_u_create, r_u_patch, r_u_avail):
                assert denied.status_code == 403
                assert denied.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    # 3. Invitations RBAC (Admin-only; Team Lead must be blocked with 403)
    for role in ("customer", "agent", "lead", "admin"):
        r_i_create = _call(
            "POST",
            "/api/v1/invitations",
            headers=headers_by_role[role],
            payload={"company_id": seed_company.id, "label": f"Invite-{role}"},
        )
        r_i_list = _call("GET", "/api/v1/invitations", headers=headers_by_role[role])
        r_i_revoke = _call(
            "POST",
            f"/api/v1/invitations/{seed_inv.id}/revoke",
            headers=headers_by_role[role],
        )
        if role == "admin":
            assert r_i_create.status_code == 201
            assert r_i_list.status_code == 200
            assert r_i_revoke.status_code == 200
        else:
            for denied in (r_i_create, r_i_list, r_i_revoke):
                assert denied.status_code == 403
                assert denied.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    # 4. Unauthenticated access returns 401 + WWW-Authenticate: Bearer on every endpoint
    unauth_endpoints = [
        ("GET", "/api/v1/companies", None),
        ("POST", "/api/v1/companies", {"name": "Unauth Co"}),
        ("GET", f"/api/v1/companies/{seed_company.id}", None),
        ("PATCH", f"/api/v1/companies/{seed_company.id}", {"name": "Unauth Patch"}),
        ("GET", "/api/v1/users", None),
        (
            "POST",
            "/api/v1/users",
            {
                "full_name": "Unauth Staff",
                "email": "unauth@nectar.com",
                "password": "Password!123",
                "role": "Support Agent",
            },
        ),
        ("GET", f"/api/v1/users/{target_agent.id}", None),
        ("PATCH", f"/api/v1/users/{target_agent.id}", {"full_name": "Unauth"}),
        (
            "PATCH",
            f"/api/v1/users/{target_agent.id}/availability",
            {"is_available_for_assignment": False},
        ),
        ("POST", "/api/v1/invitations", {"company_id": seed_company.id}),
        ("GET", "/api/v1/invitations", None),
        ("POST", f"/api/v1/invitations/{seed_inv.id}/revoke", None),
    ]
    for method, path, body in unauth_endpoints:
        res = api_client.request(method, path, json=body)
        assert res.status_code == 401
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["error"]["code"] == "UNAUTHORIZED"


def test_company_api_crud_search_validation_and_deactivation_impact(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Company CRUD, CI duplicate 409, literal search, validation, and deactivation."""
    seed_co, users = _seed_four_roles(db_session)
    lead_headers = _auth_header(users["lead"])
    agent_headers = _auth_header(users["agent"])
    cust_headers = _auth_header(users["customer"])

    # Create companies (Team Lead)
    res1 = api_client.post(
        "/api/v1/companies",
        headers=lead_headers,
        json={
            "name": "  Northstar_100% Labs  ",
            "domain": "northstar.io",
            "industry": "Biotech",
            "phone": "+1-555-0199",
            "notes": "Key account",
        },
    )
    assert res1.status_code == 201
    co1 = res1.json()
    assert co1["name"] == "Northstar_100% Labs"
    assert co1["is_active"] is True

    res2 = api_client.post(
        "/api/v1/companies",
        headers=lead_headers,
        json={"name": "Beacon Bio"},
    )
    assert res2.status_code == 201
    co2 = res2.json()

    # Case-insensitive duplicate -> 409 CONFLICT
    dup = api_client.post(
        "/api/v1/companies",
        headers=lead_headers,
        json={"name": "northstar_100% labs"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "CONFLICT"

    # Literal LIKE escaping + active filter + pagination (Support Agent read access)
    search_pct = api_client.get(
        "/api/v1/companies",
        headers=agent_headers,
        params={"search": "100%"},
    )
    assert search_pct.status_code == 200
    assert search_pct.json()["total"] == 1
    assert search_pct.json()["items"][0]["id"] == co1["id"]

    # Retrieve single + 404 missing + 422 validation errors
    get_res = api_client.get(f"/api/v1/companies/{co1['id']}", headers=agent_headers)
    assert get_res.status_code == 200
    assert get_res.json()["domain"] == "northstar.io"

    not_found = api_client.get("/api/v1/companies/999999999", headers=agent_headers)
    assert not_found.status_code == 404
    assert not_found.json()["error"]["code"] == "NOT_FOUND"

    empty_patch = api_client.patch(
        f"/api/v1/companies/{co1['id']}",
        headers=lead_headers,
        json={},
    )
    assert empty_patch.status_code == 422
    assert empty_patch.json()["error"]["code"] == "VALIDATION_ERROR"

    bad_limit = api_client.get(
        "/api/v1/companies",
        headers=agent_headers,
        params={"limit": 0},
    )
    assert bad_limit.status_code == 422
    assert bad_limit.json()["error"]["code"] == "VALIDATION_ERROR"

    # Rename conflict -> 409
    rename_dup = api_client.patch(
        f"/api/v1/companies/{co2['id']}",
        headers=lead_headers,
        json={"name": "NORTHSTAR_100% LABS"},
    )
    assert rename_dup.status_code == 409
    assert rename_dup.json()["error"]["code"] == "CONFLICT"

    # Clear optional fields cleanly and deactivate seeded customer's company
    cleared = api_client.patch(
        f"/api/v1/companies/{co1['id']}",
        headers=lead_headers,
        json={"domain": None, "notes": "   "},
    )
    assert cleared.status_code == 200
    assert cleared.json()["domain"] is None
    assert cleared.json()["notes"] is None

    deactivated = api_client.patch(
        f"/api/v1/companies/{seed_co.id}",
        headers=lead_headers,
        json={"is_active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False

    # Existing Customer token is blocked immediately when their company is inactive
    me_after = api_client.get("/api/v1/auth/me", headers=cust_headers)
    assert me_after.status_code == 403
    assert me_after.json()["error"]["code"] == "INACTIVE_COMPANY"


def test_users_api_staff_lifecycle_availability_self_protection_and_jwt_invalidation(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify staff CRUD, default availability=False, self-protection, and deactivated JWT block."""
    _, users = _seed_four_roles(db_session)
    admin_headers = _auth_header(users["admin"])

    # 1. Support Agent created without availability defaults to False; no password_hash
    res_agent = api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "full_name": "Default Off Agent",
            "email": "DefaultOff@Nectar.com",
            "password": "AgentPassword!1",
            "role": "Support Agent",
        },
    )
    assert res_agent.status_code == 201
    agent_data = res_agent.json()
    assert agent_data["email"] == "defaultoff@nectar.com"
    assert agent_data["company_id"] is None
    assert agent_data["role"] == "Support Agent"
    assert agent_data["is_available_for_assignment"] is False
    assert "password_hash" not in agent_data
    assert "password_hash" not in res_agent.text

    # 2. Explicit availability=True works for Support Agent, rejected for Lead/Admin/Customer
    res_opted = api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "full_name": "Opted In Agent",
            "email": "optedin@nectar.com",
            "password": "AgentPassword!2",
            "role": "Support Agent",
            "is_available_for_assignment": True,
        },
    )
    assert res_opted.status_code == 201
    opted_data = res_opted.json()
    assert opted_data["is_available_for_assignment"] is True

    for invalid_payload in (
        {
            "full_name": "Bad Lead",
            "email": "badlead@nectar.com",
            "password": "Password!123",
            "role": "Team Lead",
            "is_available_for_assignment": True,
        },
        {
            "full_name": "Bad Customer",
            "email": "badcust@nectar.com",
            "password": "Password!123",
            "role": "Customer",
        },
        {
            "full_name": "Extra Company Field",
            "email": "extra@nectar.com",
            "password": "Password!123",
            "role": "Admin",
            "company_id": 1,
        },
    ):
        bad_res = api_client.post("/api/v1/users", headers=admin_headers, json=invalid_payload)
        assert bad_res.status_code == 422
        assert bad_res.json()["error"]["code"] == "VALIDATION_ERROR"

    # Duplicate email -> 409
    dup_res = api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "full_name": "Dup Agent",
            "email": "defaultoff@nectar.com",
            "password": "AgentPassword!3",
            "role": "Support Agent",
        },
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "CONFLICT"

    # 3. Newly created staff account can authenticate via /api/v1/auth/login
    login_res = api_client.post(
        "/api/v1/auth/login",
        json={"email": "defaultoff@nectar.com", "password": "AgentPassword!1"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["user"]["id"] == agent_data["id"]

    # 4. Toggle Support Agent availability via /availability and reject non-agent
    avail_on = api_client.patch(
        f"/api/v1/users/{agent_data['id']}/availability",
        headers=admin_headers,
        json={"is_available_for_assignment": True},
    )
    assert avail_on.status_code == 200
    assert avail_on.json()["is_available_for_assignment"] is True

    avail_lead_err = api_client.patch(
        f"/api/v1/users/{users['lead'].id}/availability",
        headers=admin_headers,
        json={"is_available_for_assignment": True},
    )
    assert avail_lead_err.status_code == 422
    assert avail_lead_err.json()["error"]["code"] == "INVALID_AVAILABILITY"

    # 5. Promoting available agent -> Team Lead resets availability to False
    promoted = api_client.patch(
        f"/api/v1/users/{opted_data['id']}",
        headers=admin_headers,
        json={"role": "Team Lead"},
    )
    assert promoted.status_code == 200
    assert promoted.json()["role"] == "Team Lead"
    assert promoted.json()["is_available_for_assignment"] is False

    # Customer -> Staff blocked
    cust_promote = api_client.patch(
        f"/api/v1/users/{users['customer'].id}",
        headers=admin_headers,
        json={"role": "Support Agent"},
    )
    assert cust_promote.status_code == 422
    assert cust_promote.json()["error"]["code"] == "INVALID_ROLE_TRANSITION"

    # 6. Admin self-protection (cannot self-deactivate or self-demote)
    self_deact = api_client.patch(
        f"/api/v1/users/{users['admin'].id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert self_deact.status_code == 422
    assert self_deact.json()["error"]["code"] == "SELF_DEACTIVATION_FORBIDDEN"

    self_demote = api_client.patch(
        f"/api/v1/users/{users['admin'].id}",
        headers=admin_headers,
        json={"role": "Team Lead"},
    )
    assert self_demote.status_code == 422
    assert self_demote.json()["error"]["code"] == "SELF_DEMOTION_FORBIDDEN"

    # 7. Create Admin2, issue Admin2 JWT, deactivate Admin2 via Admin1 -> Admin2 JWT returns 401
    res_admin2 = api_client.post(
        "/api/v1/users",
        headers=admin_headers,
        json={
            "full_name": "Second Admin",
            "email": "admin2-api@nectar.com",
            "password": "Admin2Password!1",
            "role": "Admin",
        },
    )
    assert res_admin2.status_code == 201
    admin2_id = res_admin2.json()["id"]

    admin2_login = api_client.post(
        "/api/v1/auth/login",
        json={"email": "admin2-api@nectar.com", "password": "Admin2Password!1"},
    )
    assert admin2_login.status_code == 200
    admin2_headers = {"Authorization": f"Bearer {admin2_login.json()['access_token']}"}
    assert api_client.get("/api/v1/users", headers=admin2_headers).status_code == 200

    deact_admin2 = api_client.patch(
        f"/api/v1/users/{admin2_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert deact_admin2.status_code == 200
    assert deact_admin2.json()["is_active"] is False

    # Stale JWT for deactivated Admin2 is rejected immediately with 401
    stale_me = api_client.get("/api/v1/auth/me", headers=admin2_headers)
    assert stale_me.status_code == 401
    assert stale_me.json()["error"]["code"] == "INVALID_TOKEN"

    stale_users = api_client.get("/api/v1/users", headers=admin2_headers)
    assert stale_users.status_code == 401
    assert stale_users.json()["error"]["code"] == "INVALID_TOKEN"

    # 8. Listing filters + missing user 404 + never expose password_hash
    list_res = api_client.get(
        "/api/v1/users",
        headers=admin_headers,
        params={"role": "Support Agent", "is_available_for_assignment": True},
    )
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 1
    assert list_res.json()["items"][0]["id"] == agent_data["id"]
    assert "password_hash" not in list_res.text

    missing_user = api_client.get("/api/v1/users/999999999", headers=admin_headers)
    assert missing_user.status_code == 404
    assert missing_user.json()["error"]["code"] == "NOT_FOUND"


def test_invitations_api_create_list_revoke_and_registration_flow(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify invitation generation, hash/plaintext protection, registration, and revocation."""
    active_co, users = _seed_four_roles(db_session)
    inactive_co = Company(name="Inactive Invite Co", is_active=False)
    db_session.add(inactive_co)
    db_session.commit()

    admin_headers = _auth_header(users["admin"])

    # Validation / missing company / inactive company checks
    missing_co = api_client.post(
        "/api/v1/invitations",
        headers=admin_headers,
        json={"company_id": 999999999},
    )
    assert missing_co.status_code == 404
    assert missing_co.json()["error"]["code"] == "NOT_FOUND"

    inact_co_res = api_client.post(
        "/api/v1/invitations",
        headers=admin_headers,
        json={"company_id": inactive_co.id},
    )
    assert inact_co_res.status_code == 422
    assert inact_co_res.json()["error"]["code"] == "INACTIVE_COMPANY"

    past_expiry = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    bad_expiry = api_client.post(
        "/api/v1/invitations",
        headers=admin_headers,
        json={"company_id": active_co.id, "expires_at": past_expiry},
    )
    assert bad_expiry.status_code == 422
    assert bad_expiry.json()["error"]["code"] == "VALIDATION_ERROR"

    # Create invitation -> 201, plaintext disclosed ONCE, no code_hash exposed
    future_expiry = (datetime.now(UTC) + timedelta(days=5)).isoformat()
    created_res = api_client.post(
        "/api/v1/invitations",
        headers=admin_headers,
        json={
            "company_id": active_co.id,
            "label": "  Enterprise Rollout  ",
            "max_uses": 2,
            "expires_at": future_expiry,
        },
    )
    assert created_res.status_code == 201
    created = created_res.json()
    plain_code = created["invitation_code"]
    assert plain_code.startswith("ND-")
    assert created["label"] == "Enterprise Rollout"
    assert created["max_uses"] == 2
    assert created["used_count"] == 0
    assert created["is_active"] is True
    assert "code_hash" not in created
    assert "code_hash" not in created_res.text

    # Listing never exposes plaintext code or code_hash
    list_res = api_client.get(
        "/api/v1/invitations",
        headers=admin_headers,
        params={"company_id": active_co.id, "is_active": True},
    )
    assert list_res.status_code == 200
    listed = list_res.json()
    assert listed["total"] == 1
    assert "code_hash" not in listed["items"][0]
    assert "invitation_code" not in listed["items"][0]
    assert plain_code not in list_res.text
    assert "code_hash" not in list_res.text

    # Customer registers using the created invitation code -> 201
    reg_res = api_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Invited API Customer",
            "email": "invited-api@nectar.com",
            "password": "CustomerPassword!123",
            "invitation_code": plain_code.lower(),
        },
    )
    assert reg_res.status_code == 201
    assert reg_res.json()["user"]["role"] == "Customer"
    assert reg_res.json()["user"]["company_id"] == active_co.id

    # Revoke invitation -> 200, used_count preserved, no secrets exposed
    revoke_res = api_client.post(
        f"/api/v1/invitations/{created['id']}/revoke",
        headers=admin_headers,
    )
    assert revoke_res.status_code == 200
    revoked = revoke_res.json()
    assert revoked["is_active"] is False
    assert revoked["used_count"] == 1
    assert "invitation_code" not in revoked
    assert "code_hash" not in revoked

    missing_rev = api_client.post(
        "/api/v1/invitations/999999999/revoke",
        headers=admin_headers,
    )
    assert missing_rev.status_code == 404
    assert missing_rev.json()["error"]["code"] == "NOT_FOUND"

    # Registration after revocation fails with 400 INVALID_INVITATION
    post_rev_reg = api_client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Too Late Customer",
            "email": "toolate-api@nectar.com",
            "password": "CustomerPassword!123",
            "invitation_code": plain_code,
        },
    )
    assert post_rev_reg.status_code == 400
    assert post_rev_reg.json()["error"]["code"] == "INVALID_INVITATION"


def test_openapi_documents_all_module3_routes_and_bearer_auth(
    api_client: TestClient,
) -> None:
    """Verify OpenAPI documents auth and all Module 3 endpoints with HTTPBearer security."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    spec = res.json()
    paths = spec["paths"]

    expected_routes = {
        "/api/v1/auth/register": {"post"},
        "/api/v1/auth/login": {"post"},
        "/api/v1/auth/me": {"get"},
        "/api/v1/companies": {"get", "post"},
        "/api/v1/companies/{company_id}": {"get", "patch"},
        "/api/v1/users": {"get", "post"},
        "/api/v1/users/{user_id}": {"get", "patch"},
        "/api/v1/users/{user_id}/availability": {"patch"},
        "/api/v1/invitations": {"get", "post"},
        "/api/v1/invitations/{invitation_id}/revoke": {"post"},
    }
    for path, methods in expected_routes.items():
        assert path in paths
        assert methods.issubset(set(paths[path].keys()))

    assert "HTTPBearer" in spec["components"]["securitySchemes"]
