"""Idempotent demo-data seed script for local evaluation and Docker Compose startup.

Usage (from repository root):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\seed.py
Usage (from backend/ directory, e.g. inside Docker container):
    python -m scripts.seed

Demo Evaluation Accounts (non-production only; default password can be overridden
via the SEED_DEMO_PASSWORD environment variable before seeding):
    - Admin:         admin@nectardesk.demo
    - Team Lead:     lead@nectardesk.demo
    - Support Agent: agent1@nectardesk.demo (available for round-robin)
    - Support Agent: agent2@nectardesk.demo (available for round-robin)
    - Customer:      customer.acme@nectardesk.demo (Acme Cloud Corp)
    - Customer:      customer.beacon@nectardesk.demo (Beacon Retail Ltd)
    - Default demo password: NectarDemo#2026
    - Active Company Invitation Codes:
        * ACME-DEMO-2026   -> Acme Cloud Corp
        * BEACON-DEMO-2026 -> Beacon Retail Ltd

Safety Guarantees:
    - Refuses to execute when APP_ENV=production.
    - Serializes concurrent invocations with a PostgreSQL transaction advisory lock.
    - Never overwrites existing users, passwords, companies, contacts, invitations,
      SLA policies, tickets, or notifications.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import logging
import os
from pathlib import Path
import sys

from sqlalchemy import select, text
from sqlalchemy.orm import Session

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.ai.category_classifier import combine_ticket_text  # noqa: E402
from app.ai.service import (  # noqa: E402
    get_category_ai_service,
    get_priority_ai_service,
    get_sentiment_ai_service,
)
from app.core.config import get_settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_invitation_code, hash_password  # noqa: E402
from app.models.company import Company  # noqa: E402
from app.models.company_invitation import CompanyInvitation  # noqa: E402
from app.models.contact import Contact  # noqa: E402
from app.models.enums import (  # noqa: E402
    AiClassificationSource,
    AssignmentType,
    NotificationEventType,
    SentimentLabel,
    StatusChangeSource,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.models.round_robin_state import RoundRobinState  # noqa: E402
from app.models.sla_policy import SlaPolicy  # noqa: E402
from app.models.ticket import Ticket  # noqa: E402
from app.models.ticket_assignment import TicketAssignment  # noqa: E402
from app.models.ticket_comment import TicketComment  # noqa: E402
from app.models.ticket_sla_pause import TicketSlaPause  # noqa: E402
from app.models.ticket_status_history import TicketStatusHistory  # noqa: E402
from app.models.user import User  # noqa: E402
from app.repositories import (  # noqa: E402
    company_repository,
    contact_repository,
    invitation_repository,
    notification_repository,
    sla_policy_repository,
    user_repository,
)

logger = logging.getLogger(__name__)

# Fixed 64-bit key ("NDSEED" ASCII hex) for pg_advisory_xact_lock serialization.
_SEED_ADVISORY_LOCK_KEY = 0x4E4453454544
DEFAULT_DEMO_PASSWORD = "NectarDemo#2026"

DEMO_COMPANY_SPECS = (
    {
        "key": "acme",
        "name": "Acme Cloud Corp",
        "domain": "acmecloud.demo",
        "industry": "SaaS Infrastructure",
        "phone": "+1-555-0100",
        "notes": "Demo enterprise SaaS customer workspace.",
    },
    {
        "key": "beacon",
        "name": "Beacon Retail Ltd",
        "domain": "beaconretail.demo",
        "industry": "E-Commerce Retail",
        "phone": "+1-555-0200",
        "notes": "Secondary demo customer workspace for company isolation verification.",
    },
)

DEMO_INVITATION_SPECS = (
    {
        "company_key": "acme",
        "code": "ACME-DEMO-2026",
        "label": "Demo Evaluation Code - Acme Cloud Corp",
        "max_uses": 50,
    },
    {
        "company_key": "beacon",
        "code": "BEACON-DEMO-2026",
        "label": "Demo Evaluation Code - Beacon Retail Ltd",
        "max_uses": 50,
    },
)

_DEFAULT_SLA_MINUTES: dict[TicketPriority, tuple[int, int]] = {
    TicketPriority.URGENT: (60, 240),
    TicketPriority.HIGH: (240, 1440),
    TicketPriority.MEDIUM: (480, 2880),
    TicketPriority.LOW: (1440, 4320),
}


@dataclass(frozen=True)
class SeedSummary:
    """Counts of newly created vs already-existing records processed by seed_demo_data."""

    companies_created: int
    companies_existing: int
    users_created: int
    users_existing: int
    contacts_created: int
    contacts_existing: int
    invitations_created: int
    invitations_existing: int
    tickets_created: int
    tickets_existing: int
    notifications_created: int


def resolve_demo_password(raw_password: str | None = None) -> str:
    """Return validated local demo password from explicit argument, env var, or default."""
    candidate = raw_password if raw_password is not None else os.environ.get("SEED_DEMO_PASSWORD")
    if candidate is None or candidate == "":
        return DEFAULT_DEMO_PASSWORD
    if not candidate.strip() or len(candidate) < 8 or len(candidate) > 128:
        raise ValueError("SEED_DEMO_PASSWORD must be 8-128 characters and not whitespace-only.")
    return candidate


def _ensure_sla_policies(db: Session) -> dict[TicketPriority, SlaPolicy]:
    """Ensure all four priority SLA policies exist without overwriting Admin edits."""
    policies: dict[TicketPriority, SlaPolicy] = {}
    for priority in (
        TicketPriority.URGENT,
        TicketPriority.HIGH,
        TicketPriority.MEDIUM,
        TicketPriority.LOW,
    ):
        existing = sla_policy_repository.get_by_priority(db, priority)
        if existing is not None:
            policies[priority] = existing
            continue
        first_response_minutes, resolution_minutes = _DEFAULT_SLA_MINUTES[priority]
        policy = SlaPolicy(
            priority=priority.value,
            first_response_minutes=first_response_minutes,
            resolution_minutes=resolution_minutes,
        )
        db.add(policy)
        db.flush()
        policies[priority] = policy
    return policies


def _ensure_round_robin_state(db: Session, *, now: datetime) -> RoundRobinState:
    """Ensure singleton RoundRobinState (id=1) exists without resetting existing pointer."""
    state = db.get(RoundRobinState, 1)
    if state is None:
        state = RoundRobinState(id=1, last_assigned_agent_id=None, updated_at=now)
        db.add(state)
        db.flush()
    return state


def _predict_ticket_ai_fields(
    *,
    title: str,
    description: str,
    sentiment_text: str,
    fallback_category: TicketCategory,
    fallback_priority: TicketPriority,
) -> dict[str, object]:
    """Compute local AI predictions safely with deterministic fallback metadata."""
    combined = combine_ticket_text(title, description)

    ai_category = fallback_category.value
    ai_category_confidence = 0.72
    ai_classification_source = AiClassificationSource.FALLBACK_RULES.value
    try:
        cat_pred = get_category_ai_service().predict_category(title, description)
        ai_category = TicketCategory(cat_pred.predicted_category).value
        ai_category_confidence = round(float(cat_pred.confidence), 4)
        ai_classification_source = AiClassificationSource(cat_pred.source).value
    except Exception as exc:
        logger.warning("Seed category prediction fell back safely (%s)", type(exc).__name__)

    ai_priority = fallback_priority.value
    ai_priority_confidence = 0.70
    ai_priority_source = AiClassificationSource.FALLBACK_RULES.value
    try:
        prio_pred = get_priority_ai_service().predict_priority(title, description)
        ai_priority = TicketPriority(prio_pred.predicted_priority).value
        ai_priority_confidence = round(float(prio_pred.confidence), 4)
        ai_priority_source = AiClassificationSource(prio_pred.source).value
    except Exception as exc:
        logger.warning("Seed priority prediction fell back safely (%s)", type(exc).__name__)

    ai_sentiment = SentimentLabel.NEUTRAL.value
    ai_sentiment_score = 0.60
    is_urgent_or_angry = False
    try:
        sent_pred = get_sentiment_ai_service().analyze_text(sentiment_text or combined)
        ai_sentiment = SentimentLabel(sent_pred.sentiment_label).value
        ai_sentiment_score = round(float(sent_pred.sentiment_score), 4)
        is_urgent_or_angry = bool(sent_pred.is_urgent_or_angry)
    except Exception as exc:
        logger.warning("Seed sentiment analysis fell back safely (%s)", type(exc).__name__)

    return {
        "ai_predicted_category": ai_category,
        "ai_predicted_priority": ai_priority,
        "ai_category_confidence": ai_category_confidence,
        "ai_priority_confidence": ai_priority_confidence,
        "ai_classification_source": ai_classification_source,
        "ai_priority_classification_source": ai_priority_source,
        "ai_sentiment_label": ai_sentiment,
        "ai_sentiment_score": ai_sentiment_score,
        "is_urgent_or_angry": is_urgent_or_angry,
    }


def _create_notification_if_absent(
    db: Session,
    *,
    recipient_user_id: int,
    ticket_id: int,
    event_type: NotificationEventType,
    title: str,
    message: str,
    dedup_key: str,
    created_at: datetime,
) -> int:
    """Insert a deduplicated demo notification and return 1 if created else 0."""
    inserted = notification_repository.create_deduplicated(
        db,
        recipient_user_id=recipient_user_id,
        ticket_id=ticket_id,
        event_type=event_type,
        title=title,
        message=message,
        dedup_key=dedup_key,
        created_at=created_at,
    )
    return 1 if inserted else 0


def seed_demo_data(
    db: Session,
    *,
    now: datetime | None = None,
    demo_password: str | None = None,
) -> SeedSummary:
    """Populate idempotent NectarDesk demo records inside the caller's session/transaction.

    Flushes changes without committing or rolling back so both standalone scripts and
    savepoint-isolated test suites share exact behavior.
    """
    reference_now = (now or datetime.now(UTC)).astimezone(UTC)
    resolved_password = resolve_demo_password(demo_password)

    sla_policies = _ensure_sla_policies(db)
    rr_state = _ensure_round_robin_state(db, now=reference_now)

    companies_created = 0
    companies_existing = 0
    companies: dict[str, Company] = {}
    for spec in DEMO_COMPANY_SPECS:
        existing_company = company_repository.get_by_name_ci(db, spec["name"])
        if existing_company is not None:
            companies[spec["key"]] = existing_company
            companies_existing += 1
        else:
            companies[spec["key"]] = company_repository.create(
                db,
                name=spec["name"],
                domain=spec["domain"],
                industry=spec["industry"],
                phone=spec["phone"],
                notes=spec["notes"],
                is_active=True,
            )
            companies_created += 1

    # Lazy password hash only if at least one new demo user must be created.
    cached_password_hash: str | None = None

    def _get_demo_password_hash() -> str:
        nonlocal cached_password_hash
        if cached_password_hash is None:
            cached_password_hash = hash_password(resolved_password)
        return cached_password_hash

    user_specs = (
        {
            "key": "admin",
            "full_name": "Alex Mercer",
            "email": "admin@nectardesk.demo",
            "role": UserRole.ADMIN,
            "company_id": None,
            "is_available_for_assignment": False,
        },
        {
            "key": "lead",
            "full_name": "Priya Nair",
            "email": "lead@nectardesk.demo",
            "role": UserRole.TEAM_LEAD,
            "company_id": None,
            "is_available_for_assignment": False,
        },
        {
            "key": "agent1",
            "full_name": "Jordan Lee",
            "email": "agent1@nectardesk.demo",
            "role": UserRole.SUPPORT_AGENT,
            "company_id": None,
            "is_available_for_assignment": True,
        },
        {
            "key": "agent2",
            "full_name": "Samira Khan",
            "email": "agent2@nectardesk.demo",
            "role": UserRole.SUPPORT_AGENT,
            "company_id": None,
            "is_available_for_assignment": True,
        },
        {
            "key": "customer_acme",
            "full_name": "Liam Brooks",
            "email": "customer.acme@nectardesk.demo",
            "role": UserRole.CUSTOMER,
            "company_id": companies["acme"].id,
            "is_available_for_assignment": False,
        },
        {
            "key": "customer_beacon",
            "full_name": "Elena Gomez",
            "email": "customer.beacon@nectardesk.demo",
            "role": UserRole.CUSTOMER,
            "company_id": companies["beacon"].id,
            "is_available_for_assignment": False,
        },
    )

    users_created = 0
    users_existing = 0
    users: dict[str, User] = {}
    for spec in user_specs:
        existing_user = user_repository.get_by_email_ci(db, spec["email"])
        if existing_user is not None:
            users[spec["key"]] = existing_user
            users_existing += 1
        else:
            users[spec["key"]] = user_repository.create(
                db,
                company_id=spec["company_id"],
                full_name=spec["full_name"],
                email=spec["email"],
                password_hash=_get_demo_password_hash(),
                role=spec["role"],
                is_active=True,
                is_available_for_assignment=spec["is_available_for_assignment"],
            )
            users_created += 1

    contact_specs = (
        {
            "key": "acme_primary",
            "company": companies["acme"],
            "user": users["customer_acme"],
            "full_name": "Liam Brooks",
            "email": "customer.acme@nectardesk.demo",
            "phone": "+1-555-0101",
            "job_title": "Platform Operations Lead",
        },
        {
            "key": "acme_finance",
            "company": companies["acme"],
            "user": None,
            "full_name": "Maya Patel",
            "email": "maya.patel@acmecloud.demo",
            "phone": "+1-555-0102",
            "job_title": "Finance Manager",
        },
        {
            "key": "beacon_primary",
            "company": companies["beacon"],
            "user": users["customer_beacon"],
            "full_name": "Elena Gomez",
            "email": "customer.beacon@nectardesk.demo",
            "phone": "+1-555-0201",
            "job_title": "IT Coordinator",
        },
    )

    contacts_created = 0
    contacts_existing = 0
    contacts: dict[str, Contact] = {}
    for spec in contact_specs:
        company_obj: Company = spec["company"]
        linked_user: User | None = spec["user"]
        existing_contact: Contact | None = None
        if linked_user is not None:
            existing_contact = contact_repository.get_by_user_id(db, linked_user.id)
        if existing_contact is None:
            existing_contact = contact_repository.get_by_company_and_email_ci(
                db,
                company_obj.id,
                spec["email"],
            )
        if existing_contact is not None:
            contacts[spec["key"]] = existing_contact
            contacts_existing += 1
        else:
            can_link_user = (
                linked_user is not None and linked_user.company_id == company_obj.id
            )
            contacts[spec["key"]] = contact_repository.create(
                db,
                company_id=company_obj.id,
                full_name=spec["full_name"],
                email=spec["email"],
                user_id=linked_user.id if can_link_user else None,
                phone=spec["phone"],
                job_title=spec["job_title"],
                is_active=True,
            )
            contacts_created += 1

    invitations_created = 0
    invitations_existing = 0
    for spec in DEMO_INVITATION_SPECS:
        company_obj = companies[spec["company_key"]]
        code_hash = hash_invitation_code(spec["code"])
        existing_inv = db.scalar(
            select(CompanyInvitation).where(
                (CompanyInvitation.code_hash == code_hash)
                | (
                    (CompanyInvitation.company_id == company_obj.id)
                    & (CompanyInvitation.label == spec["label"])
                )
            )
        )
        if existing_inv is not None:
            invitations_existing += 1
        else:
            invitation_repository.create(
                db,
                company_id=company_obj.id,
                code_hash=code_hash,
                label=spec["label"],
                created_by_user_id=users["admin"].id,
                max_uses=spec["max_uses"],
                expires_at=reference_now + timedelta(days=90),
                is_active=True,
            )
            invitations_created += 1

    acme = companies["acme"]
    beacon = companies["beacon"]
    acme_contact = contacts["acme_primary"]
    acme_finance_contact = contacts["acme_finance"]
    beacon_contact = contacts["beacon_primary"]
    customer_acme = users["customer_acme"]
    customer_beacon = users["customer_beacon"]
    agent1 = users["agent1"]
    agent2 = users["agent2"]
    lead = users["lead"]

    # Skip seeding tickets if required customer/contact companies don't align (existing modified DB).
    tickets_created = 0
    tickets_existing = 0
    notifications_created = 0

    ticket_specs = [
        {
            "slug": "acme-sso-502",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent1,
            "title": "Production SSO login failing with 502 error for Acme team",
            "description": (
                "Our entire engineering team is blocked from signing in through SAML SSO "
                "since 08:15 UTC. Every callback hits HTTP 502 Bad Gateway right now!"
            ),
            "category": TicketCategory.TECHNICAL,
            "priority": TicketPriority.URGENT,
            "status": TicketStatus.OPEN,
            "created_at": reference_now - timedelta(minutes=25),
            "first_responded_at": None,
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": None,
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
            ],
            "comments": [],
            "pauses": [],
            "notifications": [
                (
                    lead.id,
                    NotificationEventType.NEW_TICKET,
                    "New urgent ticket: Production SSO login failing",
                    "Acme Cloud Corp submitted an urgent SSO login ticket.",
                ),
                (
                    agent1.id,
                    NotificationEventType.TICKET_ASSIGNED,
                    "Ticket assigned: Production SSO login failing with 502 error",
                    "You were assigned an urgent Technical ticket for Acme Cloud Corp.",
                ),
            ],
        },
        {
            "slug": "acme-csv-decimals",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent2,
            "title": "CSV invoice export drops decimal cents on multi-currency rows",
            "description": (
                "When exporting monthly invoices to CSV, EUR and GBP totals truncate to "
                "whole numbers instead of keeping two decimal places."
            ),
            "category": TicketCategory.BUG,
            "priority": TicketPriority.HIGH,
            "status": TicketStatus.IN_PROGRESS,
            "created_at": reference_now - timedelta(hours=3),
            "first_responded_at": reference_now - timedelta(hours=2, minutes=15),
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": None,
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
                (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, agent2.id, StatusChangeSource.USER, "Agent investigating currency formatting"),
            ],
            "comments": [
                (
                    agent2.id,
                    False,
                    "Thanks for reporting this bug. We reproduced the rounding issue on multi-currency CSV exports and are preparing a patch.",
                    reference_now - timedelta(hours=2, minutes=15),
                ),
                (
                    agent2.id,
                    True,
                    "Internal note: Decimal truncation occurs in export_serializer.py when locale formatting casts Decimal to int.",
                    reference_now - timedelta(hours=1, minutes=45),
                ),
                (
                    customer_acme.id,
                    False,
                    "Appreciated! Let us know once the fix is ready so we can re-run our finance batch.",
                    reference_now - timedelta(hours=1, minutes=10),
                ),
            ],
            "pauses": [],
            "notifications": [
                (
                    agent2.id,
                    NotificationEventType.TICKET_ASSIGNED,
                    "Ticket assigned: CSV invoice export drops decimal cents",
                    "You were assigned a High priority Bug ticket for Acme Cloud Corp.",
                ),
                (
                    customer_acme.id,
                    NotificationEventType.TICKET_REPLY,
                    "Support replied to your CSV invoice export ticket",
                    "Samira Khan posted a public update on your ticket.",
                ),
                (
                    agent2.id,
                    NotificationEventType.TICKET_REPLY,
                    "Customer replied on CSV invoice export ticket",
                    "Liam Brooks responded on the CSV export issue.",
                ),
            ],
        },
        {
            "slug": "acme-billing-permissions",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent1,
            "title": "Update billing contact permissions for secondary finance user",
            "description": (
                "Please grant read-only invoice download permissions to our secondary "
                "finance coordinator account."
            ),
            "category": TicketCategory.ACCOUNT,
            "priority": TicketPriority.MEDIUM,
            "status": TicketStatus.WAITING_ON_CUSTOMER,
            "created_at": reference_now - timedelta(hours=5),
            "first_responded_at": reference_now - timedelta(hours=4),
            "sla_paused_at": reference_now - timedelta(hours=2),
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": None,
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
                (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, agent1.id, StatusChangeSource.USER, "Reviewing account role permissions"),
                (TicketStatus.IN_PROGRESS, TicketStatus.WAITING_ON_CUSTOMER, agent1.id, StatusChangeSource.USER, "Awaiting customer confirmation"),
            ],
            "comments": [
                (
                    agent1.id,
                    False,
                    "Please confirm the department role for Maya Patel so we can apply the requested billing permissions.",
                    reference_now - timedelta(hours=2),
                ),
            ],
            "pauses": [
                (
                    reference_now - timedelta(hours=2),
                    None,
                    None,
                    agent1.id,
                    None,
                ),
            ],
            "notifications": [
                (
                    customer_acme.id,
                    NotificationEventType.TICKET_REPLY,
                    "Action needed: Billing contact permissions ticket",
                    "Jordan Lee requested confirmation before updating billing permissions.",
                ),
            ],
        },
        {
            "slug": "acme-duplicate-charge",
            "company": acme,
            "contact": acme_finance_contact,
            "created_by": lead,
            "assigned_to": None,
            "title": "Duplicate monthly charge observed on April cloud subscription",
            "description": (
                "Our finance audit shows two identical subscription charges processed five "
                "minutes apart. Needs urgent billing reconciliation and refund."
            ),
            "category": TicketCategory.BILLING,
            "priority": TicketPriority.HIGH,
            "status": TicketStatus.NEW,
            "created_at": reference_now - timedelta(hours=5),
            "first_responded_at": None,
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": None,
            "closed_at": None,
            "first_response_breached_at": reference_now - timedelta(minutes=30),
            "first_response_breach_notified_at": reference_now - timedelta(minutes=30),
            "escalated_at": reference_now - timedelta(minutes=30),
            "history": [
                (None, TicketStatus.NEW, lead.id, StatusChangeSource.USER, "Created by Team Lead for CRM contact"),
            ],
            "comments": [],
            "pauses": [],
            "notifications": [
                (
                    lead.id,
                    NotificationEventType.NEW_TICKET,
                    "Unassigned ticket: Duplicate monthly charge observed",
                    "A High priority Billing ticket needs manual agent assignment.",
                ),
                (
                    lead.id,
                    NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
                    "SLA First-Response Breach: Duplicate monthly charge observed",
                    "First-response target exceeded and ticket was escalated to Team Lead.",
                ),
            ],
        },
        {
            "slug": "acme-webhook-tls",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent1,
            "title": "API webhook delivery timing out on TLS handshake",
            "description": (
                "Outbound event webhooks fail intermittently with TLS handshake timeout errors "
                "when connecting to our staging receiver."
            ),
            "category": TicketCategory.TECHNICAL,
            "priority": TicketPriority.MEDIUM,
            "status": TicketStatus.RESOLVED,
            "created_at": reference_now - timedelta(days=2),
            "first_responded_at": reference_now - timedelta(days=2) + timedelta(hours=1),
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 1800,
            "resolved_at": reference_now - timedelta(days=1),
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
                (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, agent1.id, StatusChangeSource.USER, "Testing webhook TLS negotiation"),
                (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, agent1.id, StatusChangeSource.USER, "Resolved after cipher suite update"),
            ],
            "comments": [
                (
                    agent1.id,
                    False,
                    (
                        "We verified the webhook TLS cipher suite and increased the outbound "
                        "handshake timeout window. Please ensure your receiver accepts TLS 1.2 "
                        "or TLS 1.3 connections and verify webhook retries now succeed."
                    ),
                    reference_now - timedelta(days=1),
                ),
            ],
            "pauses": [
                (
                    reference_now - timedelta(days=1, hours=12),
                    reference_now - timedelta(days=1, hours=11, minutes=30),
                    1800,
                    agent1.id,
                    agent1.id,
                ),
            ],
            "notifications": [],
        },
        {
            "slug": "acme-weekly-pdf-feature",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent2,
            "title": "Request to schedule weekly PDF usage summary reports",
            "description": (
                "Would it be possible to schedule automated weekly PDF usage summaries "
                "for executive stakeholders every Monday morning?"
            ),
            "category": TicketCategory.FEATURE_REQUEST,
            "priority": TicketPriority.LOW,
            "status": TicketStatus.RESOLVED,
            "created_at": reference_now - timedelta(days=3),
            "first_responded_at": reference_now - timedelta(days=3) + timedelta(hours=2),
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": reference_now - timedelta(days=2),
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
                (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, agent2.id, StatusChangeSource.USER, "Reviewed roadmap and reporting options"),
                (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, agent2.id, StatusChangeSource.USER, "Provided reporting export workaround"),
            ],
            "comments": [
                (
                    agent2.id,
                    False,
                    (
                        "We logged scheduled PDF digests with our product team for the next "
                        "reporting release. Meanwhile, you can export CSV usage reports on demand "
                        "from the reporting tab and generate PDF summaries cleanly."
                    ),
                    reference_now - timedelta(days=2),
                ),
            ],
            "pauses": [],
            "notifications": [],
        },
        {
            "slug": "acme-vpn-password-rotation",
            "company": acme,
            "contact": acme_contact,
            "created_by": customer_acme,
            "assigned_to": agent2,
            "title": "VPN client disconnects immediately after password rotation",
            "description": (
                "After rotating corporate SSO passwords, desktop VPN clients connect for "
                "two seconds and immediately drop the tunnel session."
            ),
            "category": TicketCategory.TECHNICAL,
            "priority": TicketPriority.HIGH,
            "status": TicketStatus.CLOSED,
            "created_at": reference_now - timedelta(days=10),
            "first_responded_at": reference_now - timedelta(days=10) + timedelta(hours=2),
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": reference_now - timedelta(days=9),
            "closed_at": reference_now - timedelta(days=2),
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_acme.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
                (TicketStatus.OPEN, TicketStatus.IN_PROGRESS, agent2.id, StatusChangeSource.USER, "Diagnosing cached VPN OAuth token"),
                (TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED, agent2.id, StatusChangeSource.USER, "Confirmed VPN reconnect after cache clear"),
                (TicketStatus.RESOLVED, TicketStatus.CLOSED, None, StatusChangeSource.SYSTEM_AUTO_CLOSE, "Auto-closed after 7-day reopen window"),
            ],
            "comments": [
                (
                    agent2.id,
                    False,
                    (
                        "Clearing the local VPN session token cache and re-authenticating with "
                        "the updated SSO credentials resolved the tunnel drop. Let us know if "
                        "any workstation still experiences disconnects."
                    ),
                    reference_now - timedelta(days=9),
                ),
            ],
            "pauses": [],
            "notifications": [],
        },
        {
            "slug": "beacon-tax-receipt",
            "company": beacon,
            "contact": beacon_contact,
            "created_by": customer_beacon,
            "assigned_to": agent1,
            "title": "Quarterly tax receipt missing Beacon Retail billing address",
            "description": (
                "Our quarterly tax receipt PDF generated yesterday omits the registered "
                "corporate street address needed for accounting filing."
            ),
            "category": TicketCategory.BILLING,
            "priority": TicketPriority.MEDIUM,
            "status": TicketStatus.OPEN,
            "created_at": reference_now - timedelta(hours=2),
            "first_responded_at": None,
            "sla_paused_at": None,
            "waiting_paused_seconds": 0,
            "resolved_paused_seconds": 0,
            "resolved_at": None,
            "closed_at": None,
            "first_response_breached_at": None,
            "first_response_breach_notified_at": None,
            "escalated_at": None,
            "history": [
                (None, TicketStatus.NEW, customer_beacon.id, StatusChangeSource.USER, "Ticket created via portal"),
                (TicketStatus.NEW, TicketStatus.OPEN, None, StatusChangeSource.SYSTEM_AUTO_ASSIGN, "Auto-assigned via round-robin"),
            ],
            "comments": [],
            "pauses": [],
            "notifications": [
                (
                    agent1.id,
                    NotificationEventType.TICKET_ASSIGNED,
                    "Ticket assigned: Quarterly tax receipt missing billing address",
                    "You were assigned a Medium priority Billing ticket for Beacon Retail Ltd.",
                ),
            ],
        },
    ]

    for spec in ticket_specs:
        company_obj = spec["company"]
        contact_obj = spec["contact"]
        if contact_obj.company_id != company_obj.id:
            tickets_existing += 1
            continue

        existing_ticket_id = db.scalar(
            select(Ticket.id).where(
                Ticket.company_id == company_obj.id,
                Ticket.title == spec["title"],
            )
        )
        if existing_ticket_id is not None:
            tickets_existing += 1
            continue

        priority_enum: TicketPriority = spec["priority"]
        policy = sla_policies[priority_enum]
        created_at: datetime = spec["created_at"]
        pause_shift_seconds = spec["waiting_paused_seconds"] + spec["resolved_paused_seconds"]
        first_response_due_at = created_at + timedelta(
            minutes=policy.first_response_minutes,
            seconds=pause_shift_seconds,
        )
        resolution_due_at = created_at + timedelta(
            minutes=policy.resolution_minutes,
            seconds=pause_shift_seconds,
        )

        # Prefer latest customer public comment for sentiment just like live TicketService.
        customer_comments = [
            body
            for author_id, is_internal, body, _ in spec["comments"]
            if not is_internal and author_id == spec["created_by"].id
        ]
        sentiment_input = (
            customer_comments[-1]
            if customer_comments
            else combine_ticket_text(spec["title"], spec["description"])
        )
        ai_fields = _predict_ticket_ai_fields(
            title=spec["title"],
            description=spec["description"],
            sentiment_text=sentiment_input,
            fallback_category=spec["category"],
            fallback_priority=priority_enum,
        )

        assigned_agent: User | None = spec["assigned_to"]
        ticket = Ticket(
            company_id=company_obj.id,
            contact_id=contact_obj.id,
            created_by_user_id=spec["created_by"].id,
            assigned_to_id=assigned_agent.id if assigned_agent is not None else None,
            sla_policy_id=policy.id,
            title=spec["title"],
            description=spec["description"],
            category=spec["category"].value,
            priority=priority_enum.value,
            status=spec["status"].value,
            version=1,
            sla_started_at=created_at,
            first_response_target_minutes=policy.first_response_minutes,
            resolution_target_minutes=policy.resolution_minutes,
            first_response_due_at=first_response_due_at,
            resolution_due_at=resolution_due_at,
            sla_paused_at=spec["sla_paused_at"],
            waiting_paused_seconds=spec["waiting_paused_seconds"],
            resolved_paused_seconds=spec["resolved_paused_seconds"],
            first_responded_at=spec["first_responded_at"],
            first_response_breached_at=spec["first_response_breached_at"],
            resolution_breached_at=None,
            first_response_breach_notified_at=spec["first_response_breach_notified_at"],
            resolution_breach_notified_at=None,
            escalated_at=spec["escalated_at"],
            resolved_at=spec["resolved_at"],
            closed_at=spec["closed_at"],
            created_at=created_at,
            updated_at=spec["closed_at"] or spec["resolved_at"] or created_at,
            **ai_fields,
        )
        db.add(ticket)
        db.flush()

        if assigned_agent is not None:
            db.add(
                TicketAssignment(
                    ticket_id=ticket.id,
                    assigned_to_id=assigned_agent.id,
                    assigned_by_user_id=None,
                    assignment_type=AssignmentType.ROUND_ROBIN.value,
                    assigned_at=created_at,
                    ended_at=None,
                )
            )

        for index, (from_status, to_status, actor_id, source, note) in enumerate(spec["history"]):
            db.add(
                TicketStatusHistory(
                    ticket_id=ticket.id,
                    from_status=from_status.value if from_status is not None else None,
                    to_status=to_status.value,
                    changed_by_user_id=actor_id,
                    change_source=source.value,
                    note=note,
                    created_at=created_at + timedelta(seconds=index),
                )
            )

        for author_id, is_internal, body, comment_ts in spec["comments"]:
            db.add(
                TicketComment(
                    ticket_id=ticket.id,
                    author_id=author_id,
                    body=body,
                    is_internal=is_internal,
                    created_at=comment_ts,
                    updated_at=comment_ts,
                )
            )

        for paused_at, resumed_at, duration_seconds, paused_by, resumed_by in spec["pauses"]:
            db.add(
                TicketSlaPause(
                    ticket_id=ticket.id,
                    paused_at=paused_at,
                    resumed_at=resumed_at,
                    duration_seconds=duration_seconds,
                    paused_by_user_id=paused_by,
                    resumed_by_user_id=resumed_by,
                    created_at=paused_at,
                )
            )

        db.flush()

        for recipient_id, event_type, notif_title, notif_message in spec["notifications"]:
            dedup_key = f"seed:{spec['slug']}:{event_type.value}:u{recipient_id}"
            notifications_created += _create_notification_if_absent(
                db,
                recipient_user_id=recipient_id,
                ticket_id=ticket.id,
                event_type=event_type,
                title=notif_title,
                message=notif_message,
                dedup_key=dedup_key,
                created_at=created_at,
            )

        tickets_created += 1

    # Initialize pointer only when unset and demo tickets were created cleanly.
    if rr_state.last_assigned_agent_id is None and tickets_created > 0:
        rr_state.last_assigned_agent_id = agent1.id
        rr_state.updated_at = reference_now
        db.flush()

    return SeedSummary(
        companies_created=companies_created,
        companies_existing=companies_existing,
        users_created=users_created,
        users_existing=users_existing,
        contacts_created=contacts_created,
        contacts_existing=contacts_existing,
        invitations_created=invitations_created,
        invitations_existing=invitations_existing,
        tickets_created=tickets_created,
        tickets_existing=tickets_existing,
        notifications_created=notifications_created,
    )


def run_seed() -> int:
    """Execute idempotent demo seed inside an advisory-locked transaction."""
    settings = get_settings()
    if settings.APP_ENV.strip().lower() == "production":
        print("Refusing to run seed.py when APP_ENV=production.", file=sys.stderr)
        return 1

    db = SessionLocal()
    try:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _SEED_ADVISORY_LOCK_KEY},
        )
        summary = seed_demo_data(db)
        db.commit()
        print(
            "Seed completed cleanly: "
            f"companies(+{summary.companies_created}, ={summary.companies_existing}), "
            f"users(+{summary.users_created}, ={summary.users_existing}), "
            f"contacts(+{summary.contacts_created}, ={summary.contacts_existing}), "
            f"invitations(+{summary.invitations_created}, ={summary.invitations_existing}), "
            f"tickets(+{summary.tickets_created}, ={summary.tickets_existing}), "
            f"notifications(+{summary.notifications_created})."
        )
        return 0
    except Exception as exc:
        db.rollback()
        print(f"Seed failed safely ({type(exc).__name__}).", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(run_seed())
