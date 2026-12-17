"""In-memory TF-IDF + LogisticRegression ticket category classifier and rule fallback.

This module intentionally has zero FastAPI, SQLAlchemy, or database model imports so
classification, evaluation, and deterministic fallback logic remain cleanly isolated.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
import logging
import math
import re
from typing import Protocol

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_recall_fscore_support
from sklearn.pipeline import Pipeline

logger = logging.getLogger(__name__)

SUPPORTED_CATEGORIES: tuple[str, ...] = (
    "Technical",
    "Billing",
    "Account",
    "Bug",
    "Feature Request",
    "General",
)
_SUPPORTED_CATEGORY_SET = frozenset(SUPPORTED_CATEGORIES)

SOURCE_ML_MODEL = "ml_model"
SOURCE_FALLBACK_RULES = "fallback_rules"

_DEFAULT_CONSERVATIVE_GENERAL_CONFIDENCE = 0.25
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*")


class InsufficientTrainingDataError(ValueError):
    """Raised when labeled training data cannot safely support 6-class ML training."""


class TextTicketSample(Protocol):
    """Structural protocol for any labeled ticket object with text and category."""

    @property
    def title(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def category(self) -> str: ...


@dataclass(frozen=True, slots=True)
class CategoryPrediction:
    """Category prediction result from local ML or deterministic fallback rules.

    Note: ``confidence`` is a bounded heuristic score in ``[0.0, 1.0]`` rather than
    a calibrated posterior probability guarantee.
    """

    predicted_category: str
    confidence: float
    source: str
    is_low_confidence: bool
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PerCategoryMetrics:
    """Precision, recall, F1, and support counts for one ticket category."""

    precision: float
    recall: float
    f1: float
    support: int


@dataclass(frozen=True, slots=True)
class CategoryEvaluationMetrics:
    """Held-out evaluation report across all supported ticket categories."""

    accuracy: float
    macro_f1: float
    sample_count: int
    per_category: dict[str, PerCategoryMetrics]


# Deterministic domain keyword phrases (ordered cleanly without external dependencies).
_CATEGORY_KEYWORD_PATTERNS: dict[str, tuple[tuple[str, float], ...]] = {
    "Technical": (
        ("saml", 2.0),
        ("sso", 1.8),
        ("oauth", 2.0),
        ("webhook", 2.0),
        ("tls", 1.8),
        ("ssl", 1.8),
        ("mtls", 2.0),
        ("dns", 1.8),
        ("cname", 2.0),
        ("scim", 2.0),
        ("cors", 2.0),
        ("smtp", 1.6),
        ("cidr", 2.0),
        ("firewall", 1.5),
        ("ingress", 1.6),
        ("kubernetes", 1.5),
        ("pgbouncer", 2.0),
        ("graphql", 1.8),
        ("api key", 1.6),
        ("rate limit", 1.6),
        ("429", 1.4),
        ("reverse proxy", 1.8),
        ("sdk", 1.5),
    ),
    "Billing": (
        ("invoice", 2.0),
        ("refund", 2.0),
        ("credit card", 2.0),
        ("charge", 1.5),
        ("billing", 1.8),
        ("vat", 1.8),
        ("tax", 1.6),
        ("proration", 2.0),
        ("prorated", 2.0),
        ("ach", 2.0),
        ("wire transfer", 2.0),
        ("receipt", 1.8),
        ("credit memo", 2.0),
        ("credit note", 2.0),
        ("subscription", 1.4),
        ("overage", 2.0),
        ("promo code", 2.0),
        ("quote", 1.4),
        ("ein", 1.8),
        ("currency", 1.5),
    ),
    "Account": (
        ("mfa", 2.0),
        ("2fa", 2.0),
        ("two-factor", 2.0),
        ("locked out", 2.0),
        ("lockout", 2.0),
        ("deactivate", 1.6),
        ("offboarding", 1.8),
        ("ownership", 1.8),
        ("organization owner", 2.0),
        ("invitation", 1.6),
        ("invite", 1.5),
        ("password reset", 1.8),
        ("role", 1.3),
        ("availability", 1.4),
        ("profile", 1.3),
        ("suspended", 1.6),
        ("unlock", 1.6),
        ("jwt sessions", 1.8),
        ("login", 1.2),
    ),
    "Bug": (
        ("500", 2.0),
        ("traceback", 2.0),
        ("freezes", 2.0),
        ("crash", 2.0),
        ("crashes", 2.0),
        ("blank white screen", 2.0),
        ("broken", 1.8),
        ("bug", 1.8),
        ("typeerror", 2.0),
        ("uncaught", 2.0),
        ("unhandled", 1.8),
        ("wrongly", 1.6),
        ("garbled", 2.0),
        ("truncates", 2.0),
        ("overflow", 1.8),
        ("unreachable", 1.6),
        ("randomly", 1.6),
        ("stale", 1.5),
        ("drops", 1.5),
        ("disappears", 1.8),
        ("keeps advancing", 1.8),
    ),
    "Feature Request": (
        ("feature request", 2.2),
        ("feature suggestion", 2.2),
        ("feature idea", 2.2),
        ("would love", 2.0),
        ("would greatly help", 2.0),
        ("would appreciate", 1.6),
        ("please add", 2.0),
        ("allow dark mode", 2.0),
        ("dark mode", 1.8),
        ("hotkeys", 2.0),
        ("keyboard shortcuts", 2.0),
        ("saved filter", 2.0),
        ("bulk", 1.5),
        ("custom fields", 1.8),
        ("template fields", 1.8),
        ("slack channel", 1.6),
        ("microsoft teams", 1.8),
        ("scheduled weekly", 1.8),
        ("scheduled monthly", 1.8),
        ("roadmap", 0.6),
        ("it would help", 1.8),
    ),
    "General": (
        ("soc 2", 2.0),
        ("iso 27001", 2.0),
        ("gdpr", 2.0),
        ("operating hours", 2.0),
        ("support hours", 1.8),
        ("coverage hours", 2.0),
        ("onboarding walkthrough", 2.0),
        ("training session", 1.8),
        ("data residency", 2.0),
        ("retention", 1.6),
        ("vpat", 2.0),
        ("partner", 1.4),
        ("reseller", 1.8),
        ("documentation", 1.5),
        ("user guides", 1.8),
        ("release notes", 1.6),
        ("changelog", 1.6),
        ("handbook", 1.6),
    ),
}


def _normalize_whitespace(value: str) -> str:
    """Collapse repeated whitespace safely for text inputs."""
    return _WHITESPACE_RE.sub(" ", (value or "").strip())


def _clamp_unit_float(value: float) -> float:
    """Clamp any finite float into [0.0, 1.0], defaulting invalid numbers to 0.0."""
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(1.0, float(value))), 4)


def combine_ticket_text(title: str, description: str) -> str:
    """Combine ticket title and description with balanced title emphasis for TF-IDF."""
    clean_title = _normalize_whitespace(title)
    clean_description = _normalize_whitespace(description)
    if clean_title and clean_description:
        return f"{clean_title}\n{clean_title}\n{clean_description}"
    return clean_title or clean_description


def validate_training_samples(
    samples: Sequence[TextTicketSample],
    *,
    min_samples_per_class: int = 5,
) -> dict[str, int]:
    """Validate that samples cover all 6 categories above min_samples_per_class."""
    if min_samples_per_class < 2:
        raise ValueError("min_samples_per_class must be at least 2.")
    if not samples:
        raise InsufficientTrainingDataError("Training dataset is empty.")

    counts: Counter[str] = Counter()
    for idx, sample in enumerate(samples):
        category = str(sample.category).strip()
        if category not in _SUPPORTED_CATEGORY_SET:
            raise InsufficientTrainingDataError(
                f"Sample {idx} has unsupported category {category!r}."
            )
        title = _normalize_whitespace(sample.title)
        description = _normalize_whitespace(sample.description)
        if not title and not description:
            raise InsufficientTrainingDataError(
                f"Sample {idx} has empty title and description."
            )
        counts[category] += 1

    missing_or_small = [
        f"{cat} ({counts.get(cat, 0)} < {min_samples_per_class})"
        for cat in SUPPORTED_CATEGORIES
        if counts.get(cat, 0) < min_samples_per_class
    ]
    if missing_or_small:
        raise InsufficientTrainingDataError(
            "Insufficient labeled samples for categories: " + ", ".join(missing_or_small)
        )
    return {cat: counts[cat] for cat in SUPPORTED_CATEGORIES}


def _score_keyword_patterns(title: str, description: str) -> dict[str, float]:
    """Compute weighted deterministic keyword match scores per supported category."""
    norm_title = _normalize_whitespace(title).lower()
    norm_desc = _normalize_whitespace(description).lower()
    title_tokens = set(_TOKEN_RE.findall(norm_title))
    desc_tokens = set(_TOKEN_RE.findall(norm_desc))

    scores: dict[str, float] = {cat: 0.0 for cat in SUPPORTED_CATEGORIES}
    for category, patterns in _CATEGORY_KEYWORD_PATTERNS.items():
        total = 0.0
        for phrase, weight in patterns:
            if " " in phrase or "-" in phrase:
                in_title = phrase in norm_title
                in_desc = phrase in norm_desc
            else:
                in_title = phrase in title_tokens
                in_desc = phrase in desc_tokens
            if in_title:
                total += weight * 1.5
            if in_desc:
                total += weight
        scores[category] = total
    return scores


def classify_with_keyword_rules(
    title: str,
    description: str,
    *,
    fallback_reason: str = "keyword_fallback",
) -> CategoryPrediction:
    """Predict category deterministically via keywords, defaulting to low-confidence General."""
    scores = _score_keyword_patterns(title, description)
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_category, best_score = ranked[0]
    runner_up_score = ranked[1][1] if len(ranked) > 1 else 0.0

    # When both no meaningful keywords match or top categories tie closely, return General.
    if best_score < 1.5 or (best_score - runner_up_score) < 0.75:
        return CategoryPrediction(
            predicted_category="General",
            confidence=_DEFAULT_CONSERVATIVE_GENERAL_CONFIDENCE,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=True,
            fallback_reason=fallback_reason,
        )

    # Conservative rule score bounded within [0.35, 0.70] (never overclaiming certainty).
    conservative_score = _clamp_unit_float(min(0.70, 0.35 + (best_score - 1.5) * 0.06))
    return CategoryPrediction(
        predicted_category=best_category,
        confidence=conservative_score,
        source=SOURCE_FALLBACK_RULES,
        is_low_confidence=conservative_score < 0.50,
        fallback_reason=fallback_reason,
    )


class TfidfCategoryClassifier:
    """In-memory scikit-learn TF-IDF + LogisticRegression classifier with keyword fallback."""

    def __init__(self) -> None:
        self._pipeline: Pipeline | None = None
        self._is_fitted: bool = False
        self._class_counts: dict[str, int] = {}

    @property
    def is_fitted(self) -> bool:
        """Return whether the underlying ML pipeline is currently trained and ready."""
        return self._is_fitted and self._pipeline is not None

    @property
    def class_counts(self) -> dict[str, int]:
        """Return per-category sample counts used during the last successful fit."""
        return dict(self._class_counts)

    def fit(
        self,
        samples: Sequence[TextTicketSample],
        *,
        min_samples_per_class: int = 5,
    ) -> TfidfCategoryClassifier:
        """Validate labeled samples and train the TF-IDF + LogisticRegression pipeline."""
        counts = validate_training_samples(
            samples,
            min_samples_per_class=min_samples_per_class,
        )
        texts = [combine_ticket_text(s.title, s.description) for s in samples]
        labels = [str(s.category).strip() for s in samples]

        pipeline = Pipeline(
            [
                (
                    "tfidf",
                    TfidfVectorizer(
                        lowercase=True,
                        ngram_range=(1, 2),
                        sublinear_tf=True,
                        min_df=1,
                        max_features=5000,
                    ),
                ),
                (
                    "clf",
                    LogisticRegression(
                        class_weight="balanced",
                        max_iter=1000,
                        random_state=42,
                    ),
                ),
            ]
        )
        pipeline.fit(texts, labels)
        self._pipeline = pipeline
        self._is_fitted = True
        self._class_counts = counts
        return self

    def predict(
        self,
        title: str,
        description: str,
        *,
        min_confidence: float = 0.35,
        min_margin: float = 0.08,
    ) -> CategoryPrediction:
        """Predict category via ML if confident, else deterministic keyword/General fallback."""
        clean_title = _normalize_whitespace(title)
        clean_desc = _normalize_whitespace(description)
        if not clean_title and not clean_desc:
            return CategoryPrediction(
                predicted_category="General",
                confidence=_DEFAULT_CONSERVATIVE_GENERAL_CONFIDENCE,
                source=SOURCE_FALLBACK_RULES,
                is_low_confidence=True,
                fallback_reason="empty_input",
            )

        if not self.is_fitted or self._pipeline is None:
            return classify_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="model_unavailable",
            )

        combined = combine_ticket_text(clean_title, clean_desc)
        try:
            probs = self._pipeline.predict_proba([combined])[0]
            classes = list(self._pipeline.classes_)
        except Exception as exc:
            logger.warning(
                "ML category inference failed (%s); falling back to keyword rules.",
                type(exc).__name__,
            )
            return classify_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="ml_inference_error",
            )

        if len(classes) == 0 or len(probs) != len(classes):
            return classify_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="invalid_model_output",
            )

        paired = sorted(
            ((str(cat), float(prob)) for cat, prob in zip(classes, probs, strict=True)),
            key=lambda item: item[1],
            reverse=True,
        )
        top_category, raw_top_score = paired[0]
        raw_second_score = paired[1][1] if len(paired) > 1 else 0.0

        if not math.isfinite(raw_top_score) or not math.isfinite(raw_second_score):
            return classify_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="non_finite_model_score",
            )

        # Note: LogisticRegression predict_proba outputs are heuristic uncalibrated scores.
        top_score = _clamp_unit_float(raw_top_score)
        margin = max(0.0, raw_top_score - raw_second_score)

        if (
            top_category not in _SUPPORTED_CATEGORY_SET
            or top_score < min_confidence
            or margin < min_margin
        ):
            return classify_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="low_confidence_or_margin",
            )

        return CategoryPrediction(
            predicted_category=top_category,
            confidence=top_score,
            source=SOURCE_ML_MODEL,
            is_low_confidence=False,
            fallback_reason=None,
        )

    def evaluate_raw_ml(
        self,
        samples: Sequence[TextTicketSample],
    ) -> CategoryEvaluationMetrics:
        """Evaluate raw TF-IDF + LogisticRegression predictions on held-out samples."""
        if not self.is_fitted or self._pipeline is None:
            raise RuntimeError("Classifier must be fitted before evaluation.")
        texts = [combine_ticket_text(s.title, s.description) for s in samples]
        y_true = [str(s.category).strip() for s in samples]
        y_pred = [str(label) for label in self._pipeline.predict(texts)]
        return evaluate_predictions(y_true, y_pred)

    def evaluate_with_fallback(
        self,
        samples: Sequence[TextTicketSample],
        *,
        min_confidence: float = 0.35,
        min_margin: float = 0.08,
    ) -> CategoryEvaluationMetrics:
        """Evaluate full inference path (ML gating + fallback) on held-out samples."""
        y_true = [str(s.category).strip() for s in samples]
        y_pred = [
            self.predict(
                s.title,
                s.description,
                min_confidence=min_confidence,
                min_margin=min_margin,
            ).predicted_category
            for s in samples
        ]
        return evaluate_predictions(y_true, y_pred)


def evaluate_predictions(
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> CategoryEvaluationMetrics:
    """Compute accuracy, macro F1, and per-category precision/recall/F1 metrics."""
    if not y_true or len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must be non-empty sequences of equal length.")

    overall_accuracy = float(accuracy_score(y_true, y_pred))
    macro_f1 = float(f1_score(y_true, y_pred, labels=list(SUPPORTED_CATEGORIES), average="macro", zero_division=0))
    precisions, recalls, f1s, supports = precision_recall_fscore_support(
        y_true,
        y_pred,
        labels=list(SUPPORTED_CATEGORIES),
        average=None,
        zero_division=0,
    )

    per_category: dict[str, PerCategoryMetrics] = {}
    for idx, category in enumerate(SUPPORTED_CATEGORIES):
        per_category[category] = PerCategoryMetrics(
            precision=round(float(precisions[idx]), 4),
            recall=round(float(recalls[idx]), 4),
            f1=round(float(f1s[idx]), 4),
            support=int(supports[idx]),
        )

    return CategoryEvaluationMetrics(
        accuracy=round(overall_accuracy, 4),
        macro_f1=round(macro_f1, 4),
        sample_count=len(y_true),
        per_category=per_category,
    )
