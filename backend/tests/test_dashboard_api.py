"""HTTP integration, RBAC, tenant isolation, and SLA-pause tests for GET /api/v1/dashboard."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.core.exceptions import ForbiddenError
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import (
    Company,
    Contact,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)
from app.repositories import company_repository, contact_repository, user_repository
from app.services import dashboard_service

TEST_SECRET_KEY = "phase2-dashboard-api-jwt-secret-at-least-48-1"
TEST_INVITATION_PEPPER = "phase2-dashboard-api-pepper-at-least-48-1"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_api_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Isolate settings with background scheduler disabled for dashboard tests."""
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
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_header(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=UserRole(user.role),
        company_id=user.company_id,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


def _create_company(db: Session, name: str, *, is_active: bool = True) -> Company:
    return company_repository.create(db, name=name, is_active=is_active)


def _create_user(
    db: Session,
    *,
    email: str,
    full_name: str,
    role: UserRole,
    company_id: int | None = None,
    is_active: bool = True,
    is_available: bool = False,
) -> User:
    return user_repository.create(
        db,
        company_id=company_id,
        full_name=full_name,
        email=email,
        password_hash=hash_password("DashPass#123"),
        role=role,
        is_active=is_active,
        is_available_for_assignment=is_available,
    )


def _create_contact(db: Session, company: Company, user: User) -> Contact:
    return contact_repository.create(
        db,
        company_id=company.id,
        full_name=user.full_name,
        email=user.email,
        user_id=user.id,
        is_active=True,
    )


def _insert_ticket(
    db: Session,
    *,
    company: Company,
    contact: Contact,
    created_by: User,
    assigned_to: User | None,
    title: str,
    category: TicketCategory,
    priority: TicketPriority,
    status: TicketStatus,
    now: datetime,
    sla_started_at: datetime,
    first_response_due_at: datetime,
    resolution_due_at: datetime,
    first_responded_at: datetime | None = None,
    sla_paused_at: datetime | None = None,
    waiting_paused_seconds: int = 0,
    resolved_paused_seconds: int = 0,
    resolved_at: datetime | None = None,
    closed_at: datetime | None = None,
    first_response_breached_at: datetime | None = None,
    resolution_breached_at: datetime | None = None,
    escalated_at: datetime | None = None,
    is_urgent_or_angry: bool = False,
) -> Ticket:
    ticket = Ticket(
        company_id=company.id,
        contact_id=contact.id,
        created_by_user_id=created_by.id,
        assigned_to_id=assigned_to.id if assigned_to is not None else None,
        title=title,
        description=f"Detailed description for {title}",
        category=category.value,
        priority=priority.value,
        status=status.value,
        version=1,
        sla_started_at=sla_started_at,
        first_response_target_minutes=60,
        resolution_target_minutes=240,
        first_response_due_at=first_response_due_at,
        resolution_due_at=resolution_due_at,
        sla_paused_at=sla_paused_at,
        waiting_paused_seconds=waiting_paused_seconds,
        resolved_paused_seconds=resolved_paused_seconds,
        first_responded_at=first_responded_at,
        first_response_breached_at=first_response_breached_at,
        resolution_breached_at=resolution_breached_at,
        escalated_at=escalated_at,
        resolved_at=resolved_at,
        closed_at=closed_at,
        is_urgent_or_angry=is_urgent_or_angry,
        created_at=sla_started_at,
        updated_at=now,
    )
    db.add(ticket)
    db.flush()
    return ticket


def test_dashboard_requires_active_authenticated_user(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Unauthenticated and inactive users must be rejected before returning analytics."""
    unauth = api_client.get("/api/v1/dashboard")
    assert unauth.status_code == 401

    inactive_admin = _create_user(
        db_session,
        email="inactive.dash.admin@example.com",
        full_name="Inactive Admin",
        role=UserRole.ADMIN,
        is_active=False,
    )
    db_session.flush()

    denied = api_client.get("/api/v1/dashboard", headers=_auth_header(inactive_admin))
    assert denied.status_code in (401, 403)


def test_dashboard_empty_datasets_across_all_four_roles(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """All four roles receive valid zeroed metrics and None averages when zero tickets exist."""
    company = _create_company(db_session, "Empty Workspace Co")
    customer = _create_user(
        db_session,
        email="empty.customer@example.com",
        full_name="Empty Customer",
        role=UserRole.CUSTOMER,
        company_id=company.id,
    )
    agent = _create_user(
        db_session,
        email="empty.agent@example.com",
        full_name="Empty Agent",
        role=UserRole.SUPPORT_AGENT,
        is_available=True,
    )
    lead = _create_user(
        db_session,
        email="empty.lead@example.com",
        full_name="Empty Lead",
        role=UserRole.TEAM_LEAD,
    )
    admin = _create_user(
        db_session,
        email="empty.admin@example.com",
        full_name="Empty Admin",
        role=UserRole.ADMIN,
    )
    db_session.flush()

    cust_res = api_client.get("/api/v1/dashboard", headers=_auth_header(customer))
    assert cust_res.status_code == 200
    cust_data = cust_res.json()
    assert cust_data["role"] == "Customer"
    assert cust_data["total_tickets"] == 0
    assert cust_data["open_tickets"] == 0
    assert cust_data["recent_tickets"] == []
    assert len(cust_data["status_counts"]) == 6
    assert all(item["count"] == 0 for item in cust_data["status_counts"])

    agent_res = api_client.get("/api/v1/dashboard", headers=_auth_header(agent))
    assert agent_res.status_code == 200
    agent_data = agent_res.json()
    assert agent_data["role"] == "Support Agent"
    assert agent_data["total_tickets"] == 0
    assert agent_data["sla_compliance_percent"] is None
    assert agent_data["avg_resolution_minutes"] is None

    lead_res = api_client.get("/api/v1/dashboard", headers=_auth_header(lead))
    assert lead_res.status_code == 200
    lead_data = lead_res.json()
    assert lead_data["role"] == "Team Lead"
    assert lead_data["total_tickets"] == 0
    assert lead_data["sla_compliance_percent"] is None
    assert lead_data["avg_resolution_minutes"] is None
    assert len(lead_data["tickets_per_agent"]) >= 1

    admin_res = api_client.get("/api/v1/dashboard", headers=_auth_header(admin))
    assert admin_res.status_code == 200
    admin_data = admin_res.json()
    assert admin_data["role"] == "Admin"
    assert admin_data["company_overview"]["total_companies"] >= 1
    assert admin_data["sla_compliance_percent"] is None


def test_dashboard_role_metrics_tenant_isolation_and_sla_pause_calculations(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify exact role metrics, company isolation, agent isolation, and SLA pause math."""
    now = datetime.now(UTC)

    alpha = _create_company(db_session, "Alpha Cloud")
    beta = _create_company(db_session, "Beta Systems")
    cust_alpha = _create_user(
        db_session,
        email="alpha.cust@example.com",
        full_name="Alpha Customer",
        role=UserRole.CUSTOMER,
        company_id=alpha.id,
    )
    cust_beta = _create_user(
        db_session,
        email="beta.cust@example.com",
        full_name="Beta Customer",
        role=UserRole.CUSTOMER,
        company_id=beta.id,
    )
    contact_alpha = _create_contact(db_session, alpha, cust_alpha)
    contact_beta = _create_contact(db_session, beta, cust_beta)

    agent_one = _create_user(
        db_session,
        email="dash.agent1@example.com",
        full_name="Agent One",
        role=UserRole.SUPPORT_AGENT,
        is_available=True,
    )
    agent_two = _create_user(
        db_session,
        email="dash.agent2@example.com",
        full_name="Agent Two",
        role=UserRole.SUPPORT_AGENT,
        is_available=True,
    )
    agent_idle = _create_user(
        db_session,
        email="dash.agent3@example.com",
        full_name="Agent Three Idle",
        role=UserRole.SUPPORT_AGENT,
        is_available=False,
    )
    lead = _create_user(
        db_session,
        email="dash.lead@example.com",
        full_name="Team Lead",
        role=UserRole.TEAM_LEAD,
    )
    admin = _create_user(
        db_session,
        email="dash.admin@example.com",
        full_name="System Admin",
        role=UserRole.ADMIN,
    )

    # Alpha Ticket 1: Open, assigned to Agent 1, overdue & urgent (within Alpha only)
    _insert_ticket(
        db_session,
        company=alpha,
        contact=contact_alpha,
        created_by=cust_alpha,
        assigned_to=agent_one,
        title="Alpha Overdue Open Urgent",
        category=TicketCategory.TECHNICAL,
        priority=TicketPriority.URGENT,
        status=TicketStatus.OPEN,
        now=now - timedelta(minutes=5),
        sla_started_at=now - timedelta(hours=3),
        first_response_due_at=now - timedelta(hours=2),
        resolution_due_at=now + timedelta(hours=1),
        first_responded_at=None,
        first_response_breached_at=now - timedelta(hours=1),
        escalated_at=now - timedelta(hours=1),
        is_urgent_or_angry=True,
    )

    # Alpha Ticket 2: Waiting on Customer (PAUSED!), assigned to Agent 1, due time passed
    # Because sla_paused_at is set and no breach occurred, must NOT count as overdue or non-compliant!
    _insert_ticket(
        db_session,
        company=alpha,
        contact=contact_alpha,
        created_by=cust_alpha,
        assigned_to=agent_one,
        title="Alpha Paused Waiting Ticket",
        category=TicketCategory.ACCOUNT,
        priority=TicketPriority.MEDIUM,
        status=TicketStatus.WAITING_ON_CUSTOMER,
        now=now - timedelta(minutes=10),
        sla_started_at=now - timedelta(hours=6),
        first_response_due_at=now - timedelta(hours=2),
        resolution_due_at=now - timedelta(minutes=30),
        first_responded_at=now - timedelta(hours=5),
        sla_paused_at=now - timedelta(hours=4),
    )

    # Alpha Ticket 3: Resolved by Agent 1 with 120 minutes paused (60m waiting + 60m reopen).
    # Wall-clock elapsed: 240m; active elapsed = 240 - 120 = 120.0 minutes!
    # Deadline shifted to 240m + 120m = 360m after start -> resolved_at < due -> COMPLIANT!
    _insert_ticket(
        db_session,
        company=alpha,
        contact=contact_alpha,
        created_by=cust_alpha,
        assigned_to=agent_one,
        title="Alpha Resolved With Pause",
        category=TicketCategory.BUG,
        priority=TicketPriority.HIGH,
        status=TicketStatus.RESOLVED,
        now=now - timedelta(minutes=1),
        sla_started_at=now - timedelta(minutes=240),
        first_response_due_at=now - timedelta(minutes=120),
        resolution_due_at=now + timedelta(minutes=120),
        first_responded_at=now - timedelta(minutes=210),
        waiting_paused_seconds=3600,
        resolved_paused_seconds=3600,
        resolved_at=now,
    )

    # Alpha Ticket 4: Closed by Agent 2, active resolution = 60.0 minutes, compliant.
    _insert_ticket(
        db_session,
        company=alpha,
        contact=contact_alpha,
        created_by=cust_alpha,
        assigned_to=agent_two,
        title="Alpha Closed Fast",
        category=TicketCategory.FEATURE_REQUEST,
        priority=TicketPriority.LOW,
        status=TicketStatus.CLOSED,
        now=now - timedelta(minutes=20),
        sla_started_at=now - timedelta(minutes=120),
        first_response_due_at=now,
        resolution_due_at=now + timedelta(minutes=300),
        first_responded_at=now - timedelta(minutes=100),
        resolved_at=now - timedelta(minutes=60),
        closed_at=now - timedelta(minutes=20),
    )

    # Alpha Ticket 5: New (unassigned), In SLA
    _insert_ticket(
        db_session,
        company=alpha,
        contact=contact_alpha,
        created_by=cust_alpha,
        assigned_to=None,
        title="Alpha New Unassigned",
        category=TicketCategory.GENERAL,
        priority=TicketPriority.LOW,
        status=TicketStatus.NEW,
        now=now - timedelta(minutes=2),
        sla_started_at=now - timedelta(minutes=10),
        first_response_due_at=now + timedelta(hours=8),
        resolution_due_at=now + timedelta(hours=24),
    )

    # Beta Ticket 1: In Progress, assigned to Agent 2, resolution breached (SECRET TO ALPHA!)
    _insert_ticket(
        db_session,
        company=beta,
        contact=contact_beta,
        created_by=cust_beta,
        assigned_to=agent_two,
        title="Beta Secret Outage Ticket",
        category=TicketCategory.BILLING,
        priority=TicketPriority.HIGH,
        status=TicketStatus.IN_PROGRESS,
        now=now,
        sla_started_at=now - timedelta(hours=8),
        first_response_due_at=now - timedelta(hours=4),
        resolution_due_at=now - timedelta(hours=1),
        first_responded_at=now - timedelta(hours=7),
        resolution_breached_at=now - timedelta(minutes=30),
        escalated_at=now - timedelta(minutes=30),
    )
    db_session.flush()

    # 1. Customer Alpha verification & strict tenant privacy
    alpha_res = api_client.get("/api/v1/dashboard", headers=_auth_header(cust_alpha))
    assert alpha_res.status_code == 200
    alpha_json = alpha_res.json()
    assert alpha_json["role"] == "Customer"
    assert alpha_json["company_id"] == alpha.id
    assert alpha_json["company_name"] == "Alpha Cloud"
    assert alpha_json["total_tickets"] == 5
    assert alpha_json["open_tickets"] == 3  # New + Open + Waiting on Customer

    alpha_statuses = {item["status"]: item["count"] for item in alpha_json["status_counts"]}
    assert alpha_statuses == {
        "New": 1,
        "Open": 1,
        "In Progress": 0,
        "Waiting on Customer": 1,
        "Resolved": 1,
        "Closed": 1,
    }
    assert all("Beta" not in t["title"] for t in alpha_json["recent_tickets"])
    for forbidden_key in (
        "sla_compliance_percent",
        "breached_tickets",
        "overdue_tickets",
        "tickets_per_agent",
        "company_overview",
        "avg_resolution_minutes",
    ):
        assert forbidden_key not in alpha_json
    for ticket_item in alpha_json["recent_tickets"]:
        assert "is_urgent_or_angry" not in ticket_item
        assert "is_breached" not in ticket_item
        assert "assigned_to_name" not in ticket_item

    # Customer Beta sees strictly Beta's 1 ticket
    beta_res = api_client.get("/api/v1/dashboard", headers=_auth_header(cust_beta))
    assert beta_res.status_code == 200
    beta_json = beta_res.json()
    assert beta_json["total_tickets"] == 1
    assert beta_json["open_tickets"] == 1
    assert [t["title"] for t in beta_json["recent_tickets"]] == ["Beta Secret Outage Ticket"]

    # 2. Support Agent 1 verification (3 assigned tickets: 1 overdue, 1 paused, 1 resolved=120m)
    agent1_res = api_client.get("/api/v1/dashboard", headers=_auth_header(agent_one))
    assert agent1_res.status_code == 200
    agent1_json = agent1_res.json()
    assert agent1_json["role"] == "Support Agent"
    assert agent1_json["total_tickets"] == 3
    assert agent1_json["open_tickets"] == 2
    assert agent1_json["overdue_tickets"] == 1  # Paused ticket excluded!
    assert agent1_json["breached_tickets"] == 1
    assert agent1_json["waiting_on_customer_tickets"] == 1
    assert agent1_json["urgent_or_angry_open_tickets"] == 1
    assert agent1_json["sla_evaluated_tickets"] == 3
    assert agent1_json["sla_compliant_tickets"] == 2
    assert agent1_json["sla_compliance_percent"] == pytest.approx(66.7, abs=0.1)
    assert agent1_json["avg_resolution_minutes"] == pytest.approx(120.0, abs=0.2)
    assert "tickets_per_agent" not in agent1_json
    assert "company_overview" not in agent1_json
    assert len(agent1_json["recent_tickets"]) == 3

    # 3. Team Lead verification (all 6 tickets across Alpha + Beta)
    lead_res = api_client.get("/api/v1/dashboard", headers=_auth_header(lead))
    assert lead_res.status_code == 200
    lead_json = lead_res.json()
    assert lead_json["role"] == "Team Lead"
    assert lead_json["total_tickets"] == 6
    assert lead_json["open_tickets"] == 4
    assert lead_json["unassigned_tickets"] == 1
    assert lead_json["overdue_tickets"] == 2
    assert lead_json["breached_tickets"] == 2
    assert lead_json["first_response_breached_tickets"] == 1
    assert lead_json["resolution_breached_tickets"] == 1
    assert lead_json["escalated_tickets"] == 2
    assert lead_json["sla_compliant_tickets"] == 4
    assert lead_json["sla_compliance_percent"] == pytest.approx(66.7, abs=0.1)
    # Resolved tickets: 120.0 min + 60.0 min -> mean 90.0 min
    assert lead_json["avg_resolution_minutes"] == pytest.approx(90.0, abs=0.2)
    assert "company_overview" not in lead_json

    by_agent = {a["email"]: a for a in lead_json["tickets_per_agent"]}
    assert by_agent["dash.agent1@example.com"]["assigned_tickets"] == 3
    assert by_agent["dash.agent1@example.com"]["open_tickets"] == 2
    assert by_agent["dash.agent1@example.com"]["resolved_tickets"] == 1
    assert by_agent["dash.agent1@example.com"]["breached_tickets"] == 1
    assert by_agent["dash.agent2@example.com"]["assigned_tickets"] == 2
    assert by_agent["dash.agent2@example.com"]["open_tickets"] == 1
    assert by_agent["dash.agent2@example.com"]["resolved_tickets"] == 1
    assert by_agent["dash.agent2@example.com"]["breached_tickets"] == 1
    assert by_agent["dash.agent3@example.com"]["assigned_tickets"] == 0

    # 4. Admin verification (includes system-wide metrics + company overview)
    admin_res = api_client.get("/api/v1/dashboard", headers=_auth_header(admin))
    assert admin_res.status_code == 200
    admin_json = admin_res.json()
    assert admin_json["role"] == "Admin"
    assert admin_json["total_tickets"] == 6
    assert admin_json["avg_resolution_minutes"] == pytest.approx(90.0, abs=0.2)
    company_map = {
        c["company_name"]: c for c in admin_json["company_overview"]["companies"]
    }
    assert company_map["Alpha Cloud"]["total_tickets"] == 5
    assert company_map["Alpha Cloud"]["open_tickets"] == 3
    assert company_map["Alpha Cloud"]["breached_tickets"] == 1
    assert company_map["Beta Systems"]["total_tickets"] == 1
    assert company_map["Beta Systems"]["breached_tickets"] == 1


def test_dashboard_deactivated_or_missing_company_customer_blocked(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Customers belonging to an inactive or missing company receive 403 INACTIVE_COMPANY."""
    inactive_company = _create_company(db_session, "Deactivated Client Co", is_active=False)
    inactive_co_customer = _create_user(
        db_session,
        email="deactivated.co.cust@example.com",
        full_name="Deactivated Co Customer",
        role=UserRole.CUSTOMER,
        company_id=inactive_company.id,
        is_active=True,
    )
    db_session.flush()

    http_res = api_client.get(
        "/api/v1/dashboard",
        headers=_auth_header(inactive_co_customer),
    )
    assert http_res.status_code == 403
    assert http_res.json()["error"]["code"] == "INACTIVE_COMPANY"

    with pytest.raises(ForbiddenError) as svc_exc:
        dashboard_service.get_dashboard(db_session, acting_user=inactive_co_customer)
    assert svc_exc.value.code == "INACTIVE_COMPANY"
    assert svc_exc.value.status_code == 403


def test_dashboard_openapi_documents_route_with_bearer_security(
    api_client: TestClient,
) -> None:
    """OpenAPI schema should expose /api/v1/dashboard with Bearer authentication."""
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/dashboard" in paths
    dash_get = paths["/api/v1/dashboard"]["get"]
    assert dash_get.get("security")
