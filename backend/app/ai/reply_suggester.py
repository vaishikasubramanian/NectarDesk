"""Local TF-IDF cosine-similarity reply draft generator and deterministic fallback templates.

This module intentionally has zero FastAPI, SQLAlchemy, or database model imports so
similarity scoring, PII/secret redaction, and draft generation remain isolated and testable.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
import logging
import math
import re

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.ai.category_classifier import combine_ticket_text

logger = logging.getLogger(__name__)

SOURCE_TFIDF_SIMILARITY = "tfidf_similarity"
SOURCE_FALLBACK_TEMPLATE = "fallback_template"

# Preserve negation and contrast tokens when vectorizing ticket descriptions so
# "not working" / "no access" remains distinct from affirmative statements.
_NEGATION_PRESERVED_TERMS: frozenset[str] = frozenset(
    {
        "no",
        "not",
        "never",
        "neither",
        "nor",
        "none",
        "nothing",
        "nowhere",
        "without",
        "cannot",
        "cant",
    }
)
_REPLY_STOP_WORDS: list[str] = sorted(ENGLISH_STOP_WORDS - _NEGATION_PRESERVED_TERMS)

_WHITESPACE_RE = re.compile(r"\s+")
_URI_RE = re.compile(
    r"(?:\b(?:https?|ftps?|postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|"
    r"amqps?|smtps?|ldaps?|mssql|oracle|sqlite|s3|gs|az|wss?|jdbc:[a-z0-9]+)://|"
    r"\bwww\.)[^\s<>\"')]+",
    re.IGNORECASE,
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_BEARER_RE = re.compile(
    r"(?i)\b(?:authorization\s*[:=]\s*)?bearer\s+[A-Za-z0-9._~+/=-]{4,}\b"
)
_CREDENTIAL_RE = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passcode|pin|secret|token|api[_-]?key|"
    r"access[_-]?key|secret[_-]?key|client[_-]?secret|auth[_-]?token|"
    r"reset[_-]?code|otp)\s*(?:[:=]\s*|\s+is\s+)[^\s,;\"']+"
)
_AWS_KEY_RE = re.compile(
    r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA)[A-Z0-9]{16}\b"
)
_VENDOR_SECRET_RE = re.compile(
    r"\b(?:(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{10,}|"
    r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}|"
    r"glpat-[A-Za-z0-9_-]{16,}|"
    r"xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AIza[A-Za-z0-9_-]{20,}|"
    r"SG\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,})\b"
)
_LONG_SECRET_TOKEN_RE = re.compile(
    r"\b(?=[A-Za-z0-9_-]{20,}\b)(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_-]+\b"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_TICKET_REF_RE = re.compile(
    r"(?:\b(?:ticket|tkt|inc|case)\s*#?\s*-?\d+\b|#\d{1,10}\b)",
    re.IGNORECASE,
)
_PHONE_NA_RE = re.compile(
    r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)[-.\s]?|\d{3}[-.\s])\d{3}[-.\s]\d{4}(?!\w)"
)
_PHONE_INTL_RE = re.compile(r"(?<!\w)\+[1-9](?:[\s.-]?\d){7,14}\b")
_PHONE_LABELED_RE = re.compile(
    r"(?i)\b(?:tel|phone|mobile|cell|fax)\s*[:=#]?\s*(?:\+?\d[\d\s().-]{6,16}\d)\b"
)
_GREETING_RE = re.compile(
    r"^(?:[Hh]i|[Hh]ello|[Dd]ear|[Hh]ey|[Gg]reetings)"
    r"(?:\s+(?:there|team|customer|(?:(?:Dr|Mr|Ms|Mrs|Miss|Mx|Prof)\.?\s+)?"
    r"[A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+){0,2}))?\s*[,!:]\s*",
)
_SIGNOFF_RE = re.compile(
    r"(?:^|\s)(?:best\s+regards|kind\s+regards|warm\s+regards|regards|sincerely|cheers|thank\s+you|thanks)[,!]?\s*"
    r"(?:the\s+[A-Za-z\s]+team|(?:(?:Dr|Mr|Ms|Mrs|Miss|Mx|Prof)\.?\s+)?"
    r"[A-Z][a-zA-Z'’-]+(?:\s+[A-Z][a-zA-Z'’-]+){0,2})?[.!]*\s*$",
    re.IGNORECASE,
)
_PLACEHOLDER_TOKEN_RE = re.compile(r"\[redacted-[a-z-]+\]|\[ticket-ref\]")
_FILLER_NON_CONTENT_WORDS: frozenset[str] = frozenset(
    {
        "please",
        "check",
        "see",
        "contact",
        "email",
        "call",
        "via",
        "use",
        "using",
        "try",
        "at",
        "or",
        "and",
        "the",
        "to",
        "for",
        "with",
        "on",
        "in",
        "of",
        "this",
        "that",
        "here",
        "your",
    }
)

_CATEGORY_FALLBACK_GUIDANCE: dict[str, str] = {
    "Technical": (
        "Our support engineering team is reviewing the technical symptoms, environment details, "
        "and recent configuration or integration behavior you described."
    ),
    "Billing": (
        "Our team is reviewing your billing records, invoice details, and payment timeline "
        "to clarify or resolve this discrepancy."
    ),
    "Account": (
        "Our team is checking your account configuration, access permissions, and authentication "
        "settings so we can assist safely."
    ),
    "Bug": (
        "Our team is reproducing the reported behavior and reviewing logs to pinpoint the root "
        "cause and next troubleshooting steps."
    ),
    "Feature Request": (
        "Thank you for sharing this workflow feedback. We are reviewing your use case and "
        "logging the enhancement details for product consideration."
    ),
    "General": (
        "Our support team is reviewing your inquiry and will follow up with concrete next steps."
    ),
}


@dataclass(frozen=True, slots=True)
class HistoricalResolutionCandidate:
    """In-memory DTO representing one sanitized-scope resolved ticket and public staff reply."""

    ticket_id: int
    title: str
    description: str
    category: str
    status: str
    resolved_at: datetime | None
    public_resolution_reply: str


@dataclass(frozen=True, slots=True)
class MatchedResolutionReference:
    """Grounded historical reference ticket returned alongside a TF-IDF reply draft.

    Note: ``similarity_score`` is an uncalibrated TF-IDF cosine similarity score in ``[0.0, 1.0]``,
    not a probability or semantic truth guarantee.
    """

    ticket_id: int
    title: str
    status: str
    similarity_score: float
    resolved_at: datetime | None
    resolution_reply_excerpt: str


@dataclass(frozen=True, slots=True)
class ReplyDraftSuggestion:
    """Editable draft reply generated locally from TF-IDF similarity or fallback templates."""

    draft_body: str
    source: str
    is_draft_only: bool
    fallback_reason: str | None
    analyzed_query_source: str
    similar_tickets: tuple[MatchedResolutionReference, ...]


def _normalize_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", (value or "").strip())


def _clamp_unit_float(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(1.0, float(value))), 4)


def _redact_sensitive_fragments(raw_text: str) -> str:
    """Apply ordered PII, credential, URI, JWT, secret-key, ticket-ID, and phone redactions."""
    cleaned = _normalize_whitespace(raw_text)
    if not cleaned:
        return ""

    # Redact full URIs first so user:pass@host connection strings never bypass as emails,
    # and match Bearer headers before standalone JWTs so Authorization: Bearer <jwt> redacts cleanly.
    cleaned = _URI_RE.sub("[redacted-link]", cleaned)
    cleaned = _BEARER_RE.sub("[redacted-credential]", cleaned)
    cleaned = _JWT_RE.sub("[redacted-token]", cleaned)
    cleaned = _CREDENTIAL_RE.sub("[redacted-credential]", cleaned)
    cleaned = _AWS_KEY_RE.sub("[redacted-token]", cleaned)
    cleaned = _VENDOR_SECRET_RE.sub("[redacted-token]", cleaned)
    cleaned = _EMAIL_RE.sub("[redacted-email]", cleaned)
    cleaned = _TICKET_REF_RE.sub("[ticket-ref]", cleaned)
    cleaned = _PHONE_INTL_RE.sub("[redacted-phone]", cleaned)
    cleaned = _PHONE_NA_RE.sub("[redacted-phone]", cleaned)
    cleaned = _PHONE_LABELED_RE.sub("[redacted-phone]", cleaned)
    cleaned = _LONG_SECRET_TOKEN_RE.sub("[redacted-token]", cleaned)
    return _normalize_whitespace(cleaned)


def _truncate_text(value: str, max_length: int) -> str:
    if len(value) <= max_length:
        return value
    truncated = value[: max_length - 3].rsplit(" ", 1)[0].strip()
    return f"{truncated}..." if truncated else f"{value[: max_length - 3]}..."


def sanitize_reference_title(raw_title: str, *, max_length: int = 180) -> str:
    """Sanitize a historical ticket title for staff reference; never fall back to raw input."""
    redacted = _redact_sensitive_fragments(raw_title)
    if not redacted:
        return "Related resolved ticket"
    non_redacted = _PLACEHOLDER_TOKEN_RE.sub(" ", redacted)
    alpha_tokens = re.findall(r"[A-Za-z]{2,}", non_redacted)
    meaningful = [t for t in alpha_tokens if t.lower() not in _FILLER_NON_CONTENT_WORDS]
    if len(alpha_tokens) < 2 or not meaningful:
        return "Related resolved ticket"
    return _truncate_text(redacted, max_length)


def sanitize_historical_resolution_text(
    raw_text: str,
    *,
    max_length: int = 600,
) -> str | None:
    """Redact identifiable data, ticket IDs, URIs, credentials, and personal greetings/signoffs.

    Returns ``None`` if redaction leaves empty or low-signal stub content so callers fall back safely.
    """
    cleaned = _normalize_whitespace(raw_text)
    if not cleaned:
        return None

    cleaned = _GREETING_RE.sub("", cleaned).strip()
    cleaned = _SIGNOFF_RE.sub("", cleaned).strip()
    cleaned = _redact_sensitive_fragments(cleaned)

    if not cleaned:
        return None

    redacted_count = len(_PLACEHOLDER_TOKEN_RE.findall(cleaned))
    non_redacted = _PLACEHOLDER_TOKEN_RE.sub(" ", cleaned)
    alpha_tokens = re.findall(r"[A-Za-z]{2,}", non_redacted)
    meaningful_tokens = [
        tok for tok in alpha_tokens if tok.lower() not in _FILLER_NON_CONTENT_WORDS
    ]
    if (
        len(alpha_tokens) < 4
        or len(meaningful_tokens) < 3
        or (redacted_count > 0 and len(meaningful_tokens) <= redacted_count)
    ):
        return None

    return _truncate_text(cleaned, max_length)


def _build_greeting(recipient_name: str | None) -> str:
    clean_name = _normalize_whitespace(recipient_name or "")
    if not clean_name:
        return "Hello,"
    first_token = clean_name.split(" ", 1)[0].strip(",.!:")
    if not first_token or "@" in first_token or any(ch.isdigit() for ch in first_token):
        return "Hello,"
    return f"Hello {first_token},"


def _build_opening(
    *,
    title: str,
    sentiment_label: str | None,
    is_urgent_or_angry: bool,
) -> str:
    safe_title = _normalize_whitespace(title) or "your request"
    if is_urgent_or_angry or sentiment_label in {"Angry", "Negative"}:
        return (
            f'Thank you for reaching out regarding "{safe_title}". '
            "We understand how disruptive this issue is and appreciate your patience while we address it."
        )
    return f'Thank you for contacting support regarding "{safe_title}".'


def generate_fallback_reply_draft(
    *,
    title: str,
    category: str,
    recipient_name: str | None = None,
    sentiment_label: str | None = None,
    is_urgent_or_angry: bool = False,
    analyzed_query_source: str = "ticket_body",
    fallback_reason: str = "no_resolved_history",
) -> ReplyDraftSuggestion:
    """Generate a structured, non-fabricated deterministic reply draft template."""
    greeting = _build_greeting(recipient_name)
    opening = _build_opening(
        title=title,
        sentiment_label=sentiment_label,
        is_urgent_or_angry=is_urgent_or_angry,
    )
    guidance = _CATEGORY_FALLBACK_GUIDANCE.get(
        category,
        _CATEGORY_FALLBACK_GUIDANCE["General"],
    )
    follow_up = (
        "Could you share any recent error messages, exact timestamps, or steps to help us verify "
        "the issue? We will follow up with an update shortly."
    )
    draft = f"{greeting}\n\n{opening}\n\n{guidance} {follow_up}"
    return ReplyDraftSuggestion(
        draft_body=draft,
        source=SOURCE_FALLBACK_TEMPLATE,
        is_draft_only=True,
        fallback_reason=fallback_reason,
        analyzed_query_source=analyzed_query_source,
        similar_tickets=(),
    )


def compute_tfidf_similarities(
    query_text: str,
    candidate_texts: Sequence[str],
) -> list[float]:
    """Compute uncalibrated TF-IDF cosine similarity scores in [0.0, 1.0] preserving negations."""
    clean_query = _normalize_whitespace(query_text)
    if not clean_query or not candidate_texts:
        return []

    corpus = [clean_query, *(_normalize_whitespace(text) for text in candidate_texts)]
    vectorizer = TfidfVectorizer(
        lowercase=True,
        ngram_range=(1, 2),
        sublinear_tf=True,
        min_df=1,
        max_features=5000,
        stop_words=_REPLY_STOP_WORDS,
        token_pattern=r"(?u)\b[a-zA-Z0-9][a-zA-Z0-9'-]*\b",
    )
    matrix = vectorizer.fit_transform(corpus)
    query_vector = matrix[0:1]
    candidate_matrix = matrix[1:]
    raw_scores = cosine_similarity(query_vector, candidate_matrix)[0]
    return [_clamp_unit_float(float(score)) for score in raw_scores]


class TfidfReplySuggester:
    """Stateless local TF-IDF cosine-similarity reply draft suggester with safe adaptation."""

    def suggest_reply(
        self,
        *,
        title: str,
        description: str,
        category: str,
        candidates: Sequence[HistoricalResolutionCandidate],
        latest_customer_comment: str | None = None,
        recipient_name: str | None = None,
        sentiment_label: str | None = None,
        is_urgent_or_angry: bool = False,
        min_similarity: float = 0.20,
        top_k: int = 3,
    ) -> ReplyDraftSuggestion:
        """Rank same-company resolved candidates via TF-IDF cosine similarity and adapt safely."""
        clean_title = _normalize_whitespace(title)
        clean_desc = _normalize_whitespace(description)
        clean_comment = _normalize_whitespace(latest_customer_comment or "")
        analyzed_query_source = (
            "ticket_body_and_customer_comment" if clean_comment else "ticket_body"
        )
        query_text = _normalize_whitespace(
            f"{combine_ticket_text(clean_title, clean_desc)} {clean_comment}"
        )

        if not query_text:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="empty_query",
            )

        if not candidates:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="no_resolved_history",
            )

        candidate_docs = [
            combine_ticket_text(item.title, item.description) for item in candidates
        ]
        try:
            scores = compute_tfidf_similarities(query_text, candidate_docs)
        except ValueError:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="empty_vocabulary",
            )
        except Exception as exc:
            logger.warning(
                "TF-IDF reply similarity failed cleanly (%s); using fallback template.",
                type(exc).__name__,
            )
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="similarity_error",
            )

        scored: list[tuple[float, HistoricalResolutionCandidate]] = [
            (score, cand)
            for score, cand in zip(scores, candidates, strict=True)
            if score >= min_similarity
        ]
        if not scored:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="below_similarity_threshold",
            )

        scored.sort(
            key=lambda pair: (
                pair[0],
                pair[1].resolved_at.timestamp() if pair[1].resolved_at is not None else 0.0,
                pair[1].ticket_id,
            ),
            reverse=True,
        )

        safe_references: list[MatchedResolutionReference] = []
        adapted_top_resolution: str | None = None
        for score, cand in scored:
            sanitized_excerpt = sanitize_historical_resolution_text(
                cand.public_resolution_reply,
                max_length=450,
            )
            if sanitized_excerpt is None:
                continue
            if adapted_top_resolution is None:
                adapted_top_resolution = sanitized_excerpt
            safe_title = sanitize_reference_title(cand.title, max_length=180)
            safe_references.append(
                MatchedResolutionReference(
                    ticket_id=cand.ticket_id,
                    title=safe_title,
                    status=cand.status,
                    similarity_score=score,
                    resolved_at=cand.resolved_at,
                    resolution_reply_excerpt=sanitized_excerpt,
                )
            )
            if len(safe_references) >= top_k:
                break

        if adapted_top_resolution is None or not safe_references:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="unsafe_or_unusable_resolution",
            )

        greeting = _build_greeting(recipient_name)
        opening = _build_opening(
            title=clean_title,
            sentiment_label=sentiment_label,
            is_urgent_or_angry=is_urgent_or_angry,
        )
        draft = (
            f"{greeting}\n\n"
            f"{opening}\n\n"
            "As a suggested next step based on a similar resolved case, please try the following:\n"
            f"{adapted_top_resolution}\n\n"
            "Please let us know if that helps resolve the behavior or if you are still seeing the issue."
        )
        return ReplyDraftSuggestion(
            draft_body=draft,
            source=SOURCE_TFIDF_SIMILARITY,
            is_draft_only=True,
            fallback_reason=None,
            analyzed_query_source=analyzed_query_source,
            similar_tickets=tuple(safe_references),
        )
