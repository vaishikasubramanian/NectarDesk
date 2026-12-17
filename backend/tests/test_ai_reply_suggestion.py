"""Unit and repository isolation tests for Stage AI-2.4 reply draft suggestions."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import ValidationError
import pytest
from sqlalchemy.orm import Session

from app.ai.reply_suggester import (
    SOURCE_FALLBACK_TEMPLATE,
    SOURCE_TFIDF_SIMILARITY,
    HistoricalResolutionCandidate,
    TfidfReplySuggester,
    compute_tfidf_similarities,
    sanitize_historical_resolution_text,
    sanitize_reference_title,
)
from app.ai.service import (
    ReplySuggestionService,
    get_reply_ai_service,
    reset_reply_ai_service,
)
from app.core.config import Settings
from app.core.security import hash_password
from app.models import (
    Company,
    TicketCategory,
    TicketComment,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.repositories import (
    contact_repository,
    ticket_comment_repository,
    ticket_repository,
    user_repository,
)
from app.services import sla_service

TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "AI_REPLY_SUGGESTIONS_ENABLED": True,
        "AI_REPLY_MIN_SIMILARITY": 0.20,
        "AI_REPLY_TOP_K": 3,
        "AI_REPLY_MAX_CANDIDATES": 100,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_reply_suggester_has_no_web_or_database_imports() -> None:
    """Verify reply_suggester.py remains isolated from FastAPI, SQLAlchemy, and DB models."""
    path = Path(__file__).resolve().parents[1] / "app" / "ai" / "reply_suggester.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_roots.add(node.module)

    forbidden = {"fastapi", "sqlalchemy", "app.models", "app.core.database", "app.repositories"}
    for item in imported_roots:
        for blocked in forbidden:
            assert not item.startswith(blocked), f"Forbidden dependency imported: {item}"


def test_historical_reply_sanitization_strips_pii_credentials_urls_and_names() -> None:
    """Identifiable names, emails, URLs, secrets, phones, and ticket IDs must be redacted."""
    raw = (
        "Hi Alice Johnson, Please check Ticket #4821 at "
        "https://acme-portal.example.com/reset?token=secret123 or email "
        "alice.johnson@acme.example (phone 415-555-0199). Clear your browser SAML cache "
        "and re-upload the IdP metadata certificate. Temporary password=Spring2026! "
        "and api_key=sk_live_1234567890abcdef1234 should be rotated. Regards, Sarah Lee"
    )
    sanitized = sanitize_historical_resolution_text(raw)
    assert sanitized is not None
    assert "Alice Johnson" not in sanitized
    assert "Sarah Lee" not in sanitized
    assert "alice.johnson@acme.example" not in sanitized
    assert "acme-portal.example.com" not in sanitized
    assert "4821" not in sanitized
    assert "415-555-0199" not in sanitized
    assert "Spring2026!" not in sanitized
    assert "sk_live_1234567890abcdef1234" not in sanitized
    assert "Clear your browser SAML cache and re-upload the IdP metadata certificate" in sanitized

    # Purely sensitive / unadaptable resolution returns None so fallback template is used.
    unsafe_only = "Hi Bob, ticket #99 email bob@acme.com https://acme.example/abc password=Pass!1"
    assert sanitize_historical_resolution_text(unsafe_only) is None

    # Stub padded with filler verbs + credential keys must ALSO return None.
    padded_stub = "Hi Sam, please check https://acme.example/123 password=abc ticket #55"
    assert sanitize_historical_resolution_text(padded_stub) is None


def test_sanitization_handles_jwts_connection_uris_aws_keys_phones_honorifics_and_titles() -> None:
    """Verify JWTs, URIs, short AWS/vendor keys, intl phones, honorifics, and reference titles."""
    # 1. JWTs + space-delimited Bearer headers
    jwt_text = (
        "Hello Dr. Jane Doe: Regenerate your session without reusing Authorization: "
        "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.payloadSegment99.sigPart42 when testing SSO. "
        "Best regards, Dr. Alex Brown!"
    )
    cleaned_jwt = sanitize_historical_resolution_text(jwt_text)
    assert cleaned_jwt is not None
    assert "Dr. Jane Doe" not in cleaned_jwt
    assert "Alex Brown" not in cleaned_jwt
    assert "eyJhbGci" not in cleaned_jwt
    assert "payloadSegment99" not in cleaned_jwt
    assert "sigPart42" not in cleaned_jwt
    assert "Bearer" not in cleaned_jwt
    assert "Regenerate your session" in cleaned_jwt

    # 2. Honorific greetings (Mr., Ms., Mrs.)
    for greeting in ("Hi Mr. Robert Chen,", "Dear Ms. Priya Nair:", "Hey Mrs. O'Connor,"):
        cleaned_h = sanitize_historical_resolution_text(
            f"{greeting} Re-sync the webhook integration schedule in workspace settings."
        )
        assert cleaned_h is not None
        assert cleaned_h.startswith("Re-sync the webhook integration")

    # 3. Full connection URIs (postgres, redis, mongodb, ftp) redacted completely, not just passwords
    uri_text = (
        "Update the primary endpoint away from postgres://admin:SecretPass1@db.acme.com:5432/prod "
        "and redis://:redisSecret9@cache.internal:6379/0 or mongodb+srv://user:pw@cluster.net/db "
        "and ftp://backup:pw@files.acme.org/out before restarting workers."
    )
    cleaned_uri = sanitize_historical_resolution_text(uri_text)
    assert cleaned_uri is not None
    for leaked in (
        "postgres://",
        "redis://",
        "mongodb+srv://",
        "ftp://",
        "SecretPass1",
        "redisSecret9",
        "db.acme.com",
        "cache.internal",
        "cluster.net",
        "files.acme.org",
    ):
        assert leaked not in cleaned_uri

    # 4. AWS 20-char keys + vendor secrets
    key_text = (
        "Rotate compromised AWS key AKIAIOSFODNN7EXAMPLE and GitHub token "
        "ghp_ExampleToken1234567890abcdef inside your deployment secret store."
    )
    cleaned_keys = sanitize_historical_resolution_text(key_text)
    assert cleaned_keys is not None
    assert "AKIAIOSFODNN7EXAMPLE" not in cleaned_keys
    assert "ghp_ExampleToken" not in cleaned_keys

    # 5. International/compact phones redacted while numeric troubleshooting details stay intact
    tech_and_phone = (
        "Call support on +44 20 7946 0958 or +18005550199 if needed; HTTP 502 error occurs "
        "after 20 seconds on port 5432 for IP 10.0.1.25 running version 2.10.4 since 2026-12-17."
    )
    cleaned_tp = sanitize_historical_resolution_text(tech_and_phone)
    assert cleaned_tp is not None
    assert "+44 20 7946 0958" not in cleaned_tp
    assert "+18005550199" not in cleaned_tp
    assert "HTTP 502 error" in cleaned_tp
    assert "20 seconds" in cleaned_tp
    assert "port 5432" in cleaned_tp
    assert "10.0.1.25" in cleaned_tp
    assert "2.10.4" in cleaned_tp
    assert "2026-12-17" in cleaned_tp

    # 6. Reference titles must never fall back to raw unsanitized text
    assert sanitize_reference_title("bob@acme.com password=Secret99!") == "Related resolved ticket"
    assert (
        sanitize_reference_title("postgres://admin:pass@db.internal:5432/app")
        == "Related resolved ticket"
    )
    cleaned_ref_title = sanitize_reference_title(
        "SAML SSO error on https://secret.acme.example/idp for ops@acme.example"
    )
    assert "secret.acme.example" not in cleaned_ref_title
    assert "ops@acme.example" not in cleaned_ref_title
    assert "SAML SSO error" in cleaned_ref_title

    # And TfidfReplySuggester must sanitize titles in similar_tickets references even if unsafe
    suggester = TfidfReplySuggester()
    cand_with_secret_title = HistoricalResolutionCandidate(
        ticket_id=888,
        title="postgres://admin:SecretPass1@db.internal:5432/prod SSO login error",
        description="Users cannot complete SAML SSO login when old certificate expires.",
        category="Account",
        status="Resolved",
        resolved_at=datetime.now(UTC),
        public_resolution_reply="Clear the IdP certificate cache and re-upload active X.509 metadata.",
    )
    res = suggester.suggest_reply(
        title="SSO login not working",
        description="Users cannot complete SAML SSO login after certificate rotation.",
        category="Account",
        candidates=[cand_with_secret_title],
        min_similarity=0.20,
    )
    assert res.source == SOURCE_TFIDF_SIMILARITY
    assert len(res.similar_tickets) == 1
    assert "SecretPass1" not in res.similar_tickets[0].title
    assert "postgres://" not in res.similar_tickets[0].title
    assert "db.internal" not in res.similar_tickets[0].title


def test_negation_preservation_and_similarity_threshold_behavior() -> None:
    """TF-IDF ranking must preserve negation terms and reject irrelevant low-similarity noise."""
    query = "SSO login not working and users cannot authenticate after certificate change"
    docs = [
        "SSO authentication stopped working because users cannot verify the updated certificate",
        "Customer confirmed SSO login is working properly and users authenticate without trouble",
        "Billing invoice PDF download shows outdated quarterly VAT number",
    ]
    scores = compute_tfidf_similarities(query, docs)
    assert len(scores) == 3
    assert all(0.0 <= s <= 1.0 for s in scores)
    # Relevant negative/broken match exceeds default threshold and ranks above unrelated docs.
    assert scores[0] >= 0.20
    assert scores[0] > scores[1]
    assert scores[2] < 0.20

    suggester = TfidfReplySuggester()
    now = datetime.now(UTC)
    candidates = [
        HistoricalResolutionCandidate(
            ticket_id=101,
            title="SAML SSO login not working after IdP certificate update",
            description="Users cannot complete SSO sign-in after rotating certificate.",
            category="Account",
            status="Resolved",
            resolved_at=now - timedelta(days=2),
            public_resolution_reply=(
                "Hi Priya Patel, Re-importing the active X.509 certificate under Security -> "
                "SSO Settings resolves the signature mismatch. Contact secops@oldcorp.example "
                "or see Ticket #101 if needed. Thanks, Agent Mike"
            ),
        ),
        HistoricalResolutionCandidate(
            ticket_id=102,
            title="Quarterly CSV export formatting question",
            description="Asking where to change CSV delimiter for monthly billing invoices.",
            category="Billing",
            status="Closed",
            resolved_at=now - timedelta(days=1),
            public_resolution_reply="You can select semicolon delimiter in Billing -> Export Preferences.",
        ),
    ]

    result = suggester.suggest_reply(
        title="SSO login not working",
        description="Users cannot authenticate after our IdP certificate expired.",
        category="Account",
        candidates=candidates,
        recipient_name="Jordan Taylor",
        sentiment_label="Negative",
        is_urgent_or_angry=False,
        min_similarity=0.20,
        top_k=3,
    )
    assert result.source == SOURCE_TFIDF_SIMILARITY
    assert result.is_draft_only is True
    assert result.fallback_reason is None
    assert len(result.similar_tickets) == 1
    ref = result.similar_tickets[0]
    assert ref.ticket_id == 101
    assert ref.similarity_score >= 0.20
    assert "Priya" not in result.draft_body
    assert "Agent Mike" not in result.draft_body
    assert "secops@oldcorp.example" not in result.draft_body
    assert "#101" not in result.draft_body
    assert "Re-importing the active X.509 certificate" in result.draft_body
    assert result.draft_body.startswith("Hello Jordan,")
    # Never claims fix is already verified on the active ticket or leaks internal sentiment labels.
    assert "Negative" not in result.draft_body

    # Unrelated query falls below 0.20 threshold -> deterministic fallback template.
    unrelated = suggester.suggest_reply(
        title="Dark mode font contrast suggestion",
        description="Would love darker gray labels on navigation tooltips in future release.",
        category="Feature Request",
        candidates=candidates,
        min_similarity=0.20,
    )
    assert unrelated.source == SOURCE_FALLBACK_TEMPLATE
    assert unrelated.is_draft_only is True
    assert unrelated.fallback_reason == "below_similarity_threshold"
    assert unrelated.similar_tickets == ()


def test_fallback_templates_service_resilience_and_settings_validation() -> None:
    """Empty history, stopword-only input, disabled setting, unsafe replies, and crashes fall back safely."""
    service = ReplySuggestionService(settings=_make_settings())

    # Empty historical pool
    no_hist = service.suggest_reply(
        title="Invoice error",
        description="Billing tax line item looks wrong",
        category="Billing",
        candidates=[],
        sentiment_label="Angry",
        is_urgent_or_angry=True,
    )
    assert no_hist.source == SOURCE_FALLBACK_TEMPLATE
    assert no_hist.fallback_reason == "no_resolved_history"
    assert "billing records" in no_hist.draft_body.lower()
    assert "Angry" not in no_hist.draft_body

    # Stopword-only query against normal candidates -> zero similarity falls back safely
    sample_cand = [
        HistoricalResolutionCandidate(
            ticket_id=50,
            title="Login issue",
            description="Password reset email delayed",
            category="Account",
            status="Resolved",
            resolved_at=datetime.now(UTC),
            public_resolution_reply="Check spam folder and retry password reset.",
        )
    ]
    stopword_query = service.suggest_reply(
        title="The and of",
        description="in to for on at",
        category="General",
        candidates=sample_cand,
    )
    assert stopword_query.source == SOURCE_FALLBACK_TEMPLATE
    assert stopword_query.fallback_reason == "below_similarity_threshold"

    # Empty-vocabulary corpus + query (only stopwords / symbols) -> empty_vocabulary handled cleanly
    stopword_cand = [
        HistoricalResolutionCandidate(
            ticket_id=52,
            title="The and",
            description="for to on",
            category="General",
            status="Resolved",
            resolved_at=datetime.now(UTC),
            public_resolution_reply="Please retry the action from settings.",
        )
    ]
    empty_vocab = service.suggest_reply(
        title="The and of",
        description="in to for on at",
        category="General",
        candidates=stopword_cand,
    )
    assert empty_vocab.source == SOURCE_FALLBACK_TEMPLATE
    assert empty_vocab.fallback_reason == "empty_vocabulary"

    # Unsafe-only candidate resolution text triggers fallback template cleanly
    unsafe_cand = [
        HistoricalResolutionCandidate(
            ticket_id=51,
            title="API auth failure troubleshooting",
            description="Troubleshooting token mismatch on API auth gateway",
            category="Technical",
            status="Resolved",
            resolved_at=datetime.now(UTC),
            public_resolution_reply="Hi Bob, ticket #51 bob@acme.com https://acme.example/reset token=SecretToken999",
        )
    ]
    unsafe_res = service.suggest_reply(
        title="API auth failure troubleshooting",
        description="Troubleshooting token mismatch on API auth gateway",
        category="Technical",
        candidates=unsafe_cand,
    )
    assert unsafe_res.source == SOURCE_FALLBACK_TEMPLATE
    assert unsafe_res.fallback_reason == "unsafe_or_unusable_resolution"

    # Disabled toggle
    disabled_service = ReplySuggestionService(
        settings=_make_settings(AI_REPLY_SUGGESTIONS_ENABLED=False)
    )
    disabled_res = disabled_service.suggest_reply(
        title="API auth failure",
        description="Token mismatch",
        category="Technical",
        candidates=sample_cand,
    )
    assert disabled_res.source == SOURCE_FALLBACK_TEMPLATE
    assert disabled_res.fallback_reason == "ai_reply_disabled"

    # Unexpected internal error inside suggester falls back cleanly
    class _BrokenSuggester:
        def suggest_reply(self, **kwargs: object) -> object:
            raise RuntimeError("Unexpected vectorizer failure")

    service._suggester = _BrokenSuggester()  # type: ignore[assignment]
    err_res = service.suggest_reply(
        title="Bug crash",
        description="App crashes on save",
        category="Bug",
        candidates=sample_cand,
    )
    assert err_res.source == SOURCE_FALLBACK_TEMPLATE
    assert err_res.fallback_reason == "service_suggestion_error"

    # Config validators reject invalid settings
    with pytest.raises(ValidationError):
        _make_settings(AI_REPLY_MIN_SIMILARITY=True)
    with pytest.raises(ValidationError):
        _make_settings(AI_REPLY_MIN_SIMILARITY=1.2)
    with pytest.raises(ValidationError):
        _make_settings(AI_REPLY_TOP_K=0)
    with pytest.raises(ValidationError):
        _make_settings(AI_REPLY_MAX_CANDIDATES=999)

    reset_reply_ai_service()
    s1 = get_reply_ai_service()
    s2 = get_reply_ai_service()
    assert s1 is s2
    reset_reply_ai_service()


def test_repository_same_company_resolved_public_staff_resolutions_sql_isolation(
    db_session: Session,
) -> None:
    """Repository query must enforce company isolation, Resolved/Closed, non-internal, and staff roles."""
    now = sla_service.utc_now()
    sla_fields = sla_service.build_initial_sla_fields(
        db_session,
        priority=TicketPriority.MEDIUM,
        now=now,
    )
    comp_a = Company(name="Reply Scope Corp A", domain="reply-a.example", is_active=True)
    comp_b = Company(name="Reply Scope Corp B", domain="reply-b.example", is_active=True)
    db_session.add_all([comp_a, comp_b])
    db_session.flush()

    pw_hash = hash_password("ReplyRepo!123")
    cust_a = user_repository.create(
        db_session,
        company_id=comp_a.id,
        full_name="Cust A",
        email="custa@reply-a.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db_session,
        company_id=comp_b.id,
        full_name="Cust B",
        email="custb@reply-b.example",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    agent = user_repository.create(
        db_session,
        company_id=None,
        full_name="Support Agent",
        email="agent@reply-repo.example",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=True,
    )
    contact_a = contact_repository.create(
        db_session,
        company_id=comp_a.id,
        user_id=cust_a.id,
        full_name="Cust A",
        email="custa@reply-a.example",
    )
    contact_b = contact_repository.create(
        db_session,
        company_id=comp_b.id,
        user_id=cust_b.id,
        full_name="Cust B",
        email="custb@reply-b.example",
        )

    def _make_ticket(company: Company, contact: object, creator: object, title: str, status: TicketStatus, resolved_at: datetime | None = None, closed_at: datetime | None = None):
        t = ticket_repository.create(
            db_session,
            company_id=company.id,
            contact_id=contact.id,
            created_by_user_id=creator.id,
            assigned_to_id=agent.id,
            title=title,
            description=f"Details for {title}",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.MEDIUM,
            status=TicketStatus.OPEN,
            created_at=now - timedelta(days=5),
            **sla_fields,
        )
        if status != TicketStatus.OPEN:
            t.status = status.value
            t.resolved_at = resolved_at
            t.closed_at = closed_at
            db_session.flush()
        return t

    target_ticket = _make_ticket(comp_a, contact_a, cust_a, "Active target", TicketStatus.OPEN)
    # 1. Valid Resolved ticket with multiple comments: older staff reply, customer reply, newer staff reply, internal note
    valid_resolved = _make_ticket(
        comp_a,
        contact_a,
        cust_a,
        "Valid Resolved Company A",
        TicketStatus.RESOLVED,
        resolved_at=now - timedelta(days=1),
    )
    db_session.add_all([
        TicketComment(ticket_id=valid_resolved.id, author_id=agent.id, body="Initial staff triage reply.", is_internal=False, created_at=now - timedelta(hours=5)),
        TicketComment(ticket_id=valid_resolved.id, author_id=cust_a.id, body="Customer follow-up message.", is_internal=False, created_at=now - timedelta(hours=4)),
        TicketComment(ticket_id=valid_resolved.id, author_id=agent.id, body="Final public staff resolution steps.", is_internal=False, created_at=now - timedelta(hours=3)),
        TicketComment(ticket_id=valid_resolved.id, author_id=agent.id, body="SECRET internal note must never leak.", is_internal=True, created_at=now - timedelta(hours=2)),
    ])

    # 2. Resolved ticket with ONLY internal note + customer reply -> MUST be excluded!
    internal_only = _make_ticket(
        comp_a,
        contact_a,
        cust_a,
        "Internal Only Company A",
        TicketStatus.CLOSED,
        resolved_at=now - timedelta(days=2),
        closed_at=now - timedelta(days=1),
    )
    db_session.add_all([
        TicketComment(ticket_id=internal_only.id, author_id=agent.id, body="Private internal debug note.", is_internal=True, created_at=now - timedelta(hours=3)),
        TicketComment(ticket_id=internal_only.id, author_id=cust_a.id, body="Customer closed confirmation.", is_internal=False, created_at=now - timedelta(hours=2)),
    ])

    # 3. Open Company A ticket with public staff reply -> MUST be excluded (not Resolved/Closed)!
    open_ticket = _make_ticket(comp_a, contact_a, cust_a, "Open Company A", TicketStatus.IN_PROGRESS)
    db_session.add(TicketComment(ticket_id=open_ticket.id, author_id=agent.id, body="Public reply on open ticket.", is_internal=False, created_at=now - timedelta(hours=1)))

    # 4. Company B Resolved ticket with public staff reply -> MUST be excluded (cross-company)!
    other_company = _make_ticket(
        comp_b,
        contact_b,
        cust_b,
        "Resolved Company B",
        TicketStatus.CLOSED,
        resolved_at=now - timedelta(hours=12),
        closed_at=now - timedelta(hours=1),
    )
    db_session.add(TicketComment(ticket_id=other_company.id, author_id=agent.id, body="Company B confidential fix.", is_internal=False, created_at=now - timedelta(hours=2)))
    db_session.commit()

    results = ticket_comment_repository.list_same_company_resolved_public_staff_resolutions(
        db_session,
        company_id=comp_a.id,
        exclude_ticket_id=target_ticket.id,
        limit=50,
    )
    assert len(results) == 1
    assert results[0]["ticket_id"] == valid_resolved.id
    assert results[0]["public_resolution_reply"] == "Final public staff resolution steps."
