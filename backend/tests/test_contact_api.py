"""Service and API integration tests for Module 4 Stage 4.1 Checkpoint 2."""

from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import Company, Contact, TicketPriority, User, UserRole
from app.repositories import contact_repository, sla_policy_repository, user_repository
from app.schemas.contact import ContactCreateRequest
from app.services import contact_service

TEST_SECRET_KEY = "contact-api-jwt-secret-key-at-least-48-chars-001"
TEST_INVITATION_PEPPER = "contact-api-invitation-pepper-at-least-48-chars-001"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_contact_api_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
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
    _patch_contact_api_settings(monkeypatch)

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


def _seed_four_roles(
    db: Session,
    password: str = "ContactApi!123",
) -> tuple[Company, Contact, dict[str, User]]:
    """Seed active users across all four roles plus a Customer-linked CRM Contact."""
    company = Company(name="Contact Test Active Co", is_active=True)
    db.add(company)
    db.flush()

    pw_hash = hash_password(password)
    customer = user_repository.create(
        db,
        company_id=company.id,
        full_name="Linked Customer",
        email="linked-cust@contacttest.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    linked_contact = contact_repository.create(
        db,
        company_id=company.id,
        user_id=customer.id,
        full_name="Linked Customer",
        email="linked-cust@contacttest.com",
        phone="+1-555-0111",
        job_title="Operations Lead",
    )
    users = {
        "customer": customer,
        "agent": user_repository.create(
            db,
            company_id=None,
            full_name="Contact Matrix Agent",
            email="contact-agent@nectar.com",
            password_hash=pw_hash,
            role=UserRole.SUPPORT_AGENT,
            is_available_for_assignment=False,
        ),
        "lead": user_repository.create(
            db,
            company_id=None,
            full_name="Contact Matrix Lead",
            email="contact-lead@nectar.com",
            password_hash=pw_hash,
            role=UserRole.TEAM_LEAD,
            is_available_for_assignment=False,
        ),
        "admin": user_repository.create(
            db,
            company_id=None,
            full_name="Contact Matrix Admin",
            email="contact-admin@nectar.com",
            password_hash=pw_hash,
            role=UserRole.ADMIN,
            is_available_for_assignment=False,
        ),
    }
    db.commit()
    return company, linked_contact, users


def test_sla_policy_repository_reads_seeded_default_policies(db_session: Session) -> None:
    """Verify sla_policy_repository returns the 4 seeded default priority policies."""
    all_policies = sla_policy_repository.list_all(db_session)
    assert [
        (p.priority, p.first_response_minutes, p.resolution_minutes)
        for p in all_policies
    ] == [
        ("Urgent", 60, 240),
        ("High", 240, 1440),
        ("Medium", 480, 2880),
        ("Low", 1440, 4320),
    ]

    high_policy = sla_policy_repository.get_by_priority(db_session, TicketPriority.HIGH)
    assert high_policy is not None
    assert high_policy.first_response_minutes == 240
    assert high_policy.resolution_minutes == 1440

    urgent_policy = sla_policy_repository.get_by_priority(db_session, "Urgent")
    assert urgent_policy is not None
    assert urgent_policy.first_response_minutes == 60


def test_contact_four_role_rbac_matrix(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify exact 4-role RBAC and 401 enforcement on all Contact API routes."""
    company, linked_contact, users = _seed_four_roles(db_session)
    headers_by_role = {role: _auth_header(u) for role, u in users.items()}

    for idx, role in enumerate(("customer", "agent", "lead", "admin"), start=1):
        r_list = api_client.get("/api/v1/contacts", headers=headers_by_role[role])
        r_get = api_client.get(
            f"/api/v1/contacts/{linked_contact.id}",
            headers=headers_by_role[role],
        )
        r_create = api_client.post(
            "/api/v1/contacts",
            headers=headers_by_role[role],
            json={
                "company_id": company.id,
                "full_name": f"RBAC Contact {idx}",
                "email": f"rbac-contact-{idx}@contacttest.com",
            },
        )
        r_patch = api_client.patch(
            f"/api/v1/contacts/{linked_contact.id}",
            headers=headers_by_role[role],
            json={"job_title": f"Updated Title {idx}"},
        )

        if role == "customer":
            for denied in (r_list, r_get, r_create, r_patch):
                assert denied.status_code == 403
                assert denied.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
        elif role == "agent":
            assert r_list.status_code == 200
            assert r_get.status_code == 200
            for denied in (r_create, r_patch):
                assert denied.status_code == 403
                assert denied.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"
        else:
            assert r_list.status_code == 200
            assert r_get.status_code == 200
            assert r_create.status_code == 201
            assert r_patch.status_code == 200

    # Unauthenticated access -> 401 UNAUTHORIZED + WWW-Authenticate: Bearer
    for method, path, body in (
        ("GET", "/api/v1/contacts", None),
        ("POST", "/api/v1/contacts", {"company_id": company.id, "full_name": "X", "email": "x@y.com"}),
        ("GET", f"/api/v1/contacts/{linked_contact.id}", None),
        ("PATCH", f"/api/v1/contacts/{linked_contact.id}", {"full_name": "Updated"}),
    ):
        res = api_client.request(method, path, json=body)
        assert res.status_code == 401
        assert res.headers.get("WWW-Authenticate") == "Bearer"
        assert res.json()["error"]["code"] == "UNAUTHORIZED"


def test_contact_crud_search_filters_pagination_and_validation_rules(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify Contact CRUD, per-company email uniqueness, search escaping, and immutable fields."""
    co1, linked_contact, users = _seed_four_roles(db_session)
    co2 = Company(name="Second Active Co", is_active=True)
    inactive_co = Company(name="Inactive Contact Co", is_active=False)
    db_session.add_all([co2, inactive_co])
    db_session.commit()

    lead_headers = _auth_header(users["lead"])
    agent_headers = _auth_header(users["agent"])

    # 1. Missing or inactive company rejected
    missing_co = api_client.post(
        "/api/v1/contacts",
        headers=lead_headers,
        json={"company_id": 999999999, "full_name": "No Company", "email": "a@b.com"},
    )
    assert missing_co.status_code == 404
    assert missing_co.json()["error"]["code"] == "NOT_FOUND"

    inact_co = api_client.post(
        "/api/v1/contacts",
        headers=lead_headers,
        json={"company_id": inactive_co.id, "full_name": "Inactive Co", "email": "a@b.com"},
    )
    assert inact_co.status_code == 422
    assert inact_co.json()["error"]["code"] == "INACTIVE_COMPANY"

    # 2. Create contacts across two companies (same email allowed in separate companies)
    c_shared_1 = api_client.post(
        "/api/v1/contacts",
        headers=lead_headers,
        json={
            "company_id": co1.id,
            "full_name": "  Maya_100% Patel  ",
            "email": "  Shared.Contact@Client.COM ",
            "phone": " +1-555-900% ",
            "job_title": "VP_Engineering",
        },
    )
    assert c_shared_1.status_code == 201
    c1_data = c_shared_1.json()
    assert c1_data["full_name"] == "Maya_100% Patel"
    assert c1_data["email"] == "shared.contact@client.com"
    assert c1_data["user_id"] is None

    # Same email case-insensitively in co1 -> 409 CONFLICT
    dup_same_co = api_client.post(
        "/api/v1/contacts",
        headers=lead_headers,
        json={
            "company_id": co1.id,
            "full_name": "Duplicate Maya",
            "email": "SHARED.CONTACT@client.com",
        },
    )
    assert dup_same_co.status_code == 409
    assert dup_same_co.json()["error"]["code"] == "CONFLICT"

    # Same email in co2 -> 201 CREATED
    c_shared_2 = api_client.post(
        "/api/v1/contacts",
        headers=lead_headers,
        json={
            "company_id": co2.id,
            "full_name": "Different Co Contact",
            "email": "shared.contact@client.com",
            "is_active": False,
        },
    )
    assert c_shared_2.status_code == 201
    c2_data = c_shared_2.json()
    assert c2_data["company_id"] == co2.id
    assert c2_data["is_active"] is False

    # 3. Search wildcard escaping (% and _), company_id, is_active, and pagination
    pct_search = api_client.get(
        "/api/v1/contacts",
        headers=agent_headers,
        params={"search": "100%"},
    )
    assert pct_search.status_code == 200
    assert pct_search.json()["total"] == 1
    assert pct_search.json()["items"][0]["id"] == c1_data["id"]

    job_search = api_client.get(
        "/api/v1/contacts",
        headers=agent_headers,
        params={"search": "VP_Eng"},
    )
    assert job_search.status_code == 200
    assert job_search.json()["total"] == 1
    assert job_search.json()["items"][0]["id"] == c1_data["id"]

    filtered_inactive = api_client.get(
        "/api/v1/contacts",
        headers=agent_headers,
        params={"is_active": False},
    )
    assert filtered_inactive.status_code == 200
    assert filtered_inactive.json()["total"] == 1
    assert filtered_inactive.json()["items"][0]["id"] == c2_data["id"]

    co1_page = api_client.get(
        "/api/v1/contacts",
        headers=agent_headers,
        params={"company_id": co1.id, "limit": 1, "offset": 1},
    )
    assert co1_page.status_code == 200
    assert co1_page.json()["total"] == 2
    assert len(co1_page.json()["items"]) == 1

    # 4. Retrieve single + 404
    missing_contact = api_client.get("/api/v1/contacts/999999999", headers=agent_headers)
    assert missing_contact.status_code == 404
    assert missing_contact.json()["error"]["code"] == "NOT_FOUND"

    # 5. Update validation: forbid empty PATCH, explicit null on required fields, company_id/user_id edits
    for bad_patch in (
        {},
        {"full_name": None},
        {"email": None},
        {"is_active": None},
        {"company_id": co2.id},
        {"user_id": users["customer"].id},
    ):
        err = api_client.patch(
            f"/api/v1/contacts/{c1_data['id']}",
            headers=lead_headers,
            json=bad_patch,
        )
        assert err.status_code == 422
        assert err.json()["error"]["code"] == "VALIDATION_ERROR"

    # Duplicate email rename within same company -> 409 CONFLICT
    dup_rename = api_client.patch(
        f"/api/v1/contacts/{c1_data['id']}",
        headers=lead_headers,
        json={"email": linked_contact.email.upper()},
    )
    assert dup_rename.status_code == 409
    assert dup_rename.json()["error"]["code"] == "CONFLICT"

    # Valid PATCH clearing optional fields & renaming
    patched = api_client.patch(
        f"/api/v1/contacts/{c1_data['id']}",
        headers=lead_headers,
        json={"full_name": "Maya Updated", "phone": None, "job_title": "   "},
    )
    assert patched.status_code == 200
    assert patched.json()["full_name"] == "Maya Updated"
    assert patched.json()["phone"] is None
    assert patched.json()["job_title"] is None


def test_contact_updates_do_not_modify_linked_user_account(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Team Lead contact email/status edits stay isolated from linked Customer User account."""
    co1, linked_contact, users = _seed_four_roles(db_session)
    lead_headers = _auth_header(users["lead"])
    customer_original_email = users["customer"].email

    # Editing linked contact's email & deactivating CRM contact succeeds for Team Lead
    res = api_client.patch(
        f"/api/v1/contacts/{linked_contact.id}",
        headers=lead_headers,
        json={"email": "crm-updated@contacttest.com", "is_active": False},
    )
    assert res.status_code == 200
    assert res.json()["email"] == "crm-updated@contacttest.com"
    assert res.json()["is_active"] is False
    assert res.json()["user_id"] == users["customer"].id

    # Linked User account email & active status remain completely unchanged
    db_session.refresh(users["customer"])
    assert users["customer"].email == customer_original_email
    assert users["customer"].is_active is True

    # Customer can still log in with original User email and call /api/v1/auth/me
    login_res = api_client.post(
        "/api/v1/auth/login",
        json={"email": customer_original_email, "password": "ContactApi!123"},
    )
    assert login_res.status_code == 200
    me_res = api_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login_res.json()['access_token']}"},
    )
    assert me_res.status_code == 200

    # Also verify integrity-error race fallback in contact_service.create_contact
    class _FakeDiag:
        constraint_name = "uq_contacts_company_email_lower"

    class _FakeOrig(Exception):
        diag = _FakeDiag()

    monkeypatch.setattr(
        "app.services.contact_service.contact_repository.create",
        lambda *_a, **_kw: (_ for _ in ()).throw(IntegrityError("INSERT", {}, _FakeOrig())),
    )
    with pytest.raises(ConflictError):
        contact_service.create_contact(
            db_session,
            ContactCreateRequest(
                company_id=co1.id,
                full_name="Race Contact",
                email="race-fallback@contacttest.com",
            ),
        )


def test_openapi_documents_contact_routes_and_excludes_future_routes(
    api_client: TestClient,
) -> None:
    """Verify OpenAPI includes /contacts CRUD + Stage 4.4 history and excludes deferred modules."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    paths = res.json()["paths"]

    assert "/api/v1/contacts" in paths
    assert {"get", "post"}.issubset(set(paths["/api/v1/contacts"].keys()))
    assert "/api/v1/contacts/{contact_id}" in paths
    assert {"get", "patch"}.issubset(set(paths["/api/v1/contacts/{contact_id}"].keys()))
    assert "/api/v1/contacts/{contact_id}/tickets" in paths
    assert "get" in paths["/api/v1/contacts/{contact_id}/tickets"]
    assert "/api/v1/dashboard" not in paths
    assert "/api/v1/ai" not in paths
