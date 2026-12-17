"""In-memory TF-IDF + LogisticRegression ticket priority classifier and rule fallback.

This module intentionally has zero FastAPI, SQLAlchemy, or database model imports so
priority classification, evaluation, and deterministic fallback remain isolated.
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
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    f1_score,
    precision_recall_fscore_support,
)
from sklearn.pipeline import Pipeline

from app.ai.category_classifier import (
    SOURCE_FALLBACK_RULES,
    SOURCE_ML_MODEL,
    InsufficientTrainingDataError,
    combine_ticket_text,
)

logger = logging.getLogger(__name__)

SUPPORTED_PRIORITIES: tuple[str, ...] = ("Urgent", "High", "Medium", "Low")
_SUPPORTED_PRIORITY_SET = frozenset(SUPPORTED_PRIORITIES)

_DEFAULT_CONSERVATIVE_MEDIUM_CONFIDENCE = 0.25
_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*")


class TextPrioritySample(Protocol):
    """Structural protocol for any labeled ticket object with text and priority."""

    @property
    def title(self) -> str: ...

    @property
    def description(self) -> str: ...

    @property
    def priority(self) -> str: ...


@dataclass(frozen=True, slots=True)
class PriorityPrediction:
    """Priority prediction result from local ML or deterministic fallback rules.

    Note: ``confidence`` is a bounded heuristic score in ``[0.0, 1.0]`` rather than
    a calibrated posterior probability guarantee.
    """

    predicted_priority: str
    confidence: float
    source: str
    is_low_confidence: bool
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PerPriorityMetrics:
    """Precision, recall, F1, and support counts for one ticket priority."""

    precision: float
    recall: float
    f1: float
    support: int


@dataclass(frozen=True, slots=True)
class PriorityEvaluationMetrics:
    """Held-out evaluation report including 4x4 confusion matrix across all priorities."""

    accuracy: float
    macro_f1: float
    sample_count: int
    labels: tuple[str, ...]
    confusion_matrix: tuple[tuple[int, ...], ...]
    per_priority: dict[str, PerPriorityMetrics]


_PRIORITY_KEYWORD_PATTERNS: dict[str, tuple[tuple[str, float], ...]] = {
    "Urgent": (
        ("outage", 2.4),
        ("completely down", 2.6),
        ("unreachable", 2.0),
        ("security breach", 2.6),
        ("security vulnerability", 2.5),
        ("account takeover", 2.5),
        ("credential leak", 2.4),
        ("credentials", 1.2),
        ("data loss", 2.5),
        ("data corruption", 2.5),
        ("503", 2.2),
        ("502", 2.2),
        ("all users", 2.0),
        ("every user", 2.0),
        ("every buyer", 2.0),
        ("every agent", 2.0),
        ("globally", 2.0),
        ("cert", 1.8),
        ("expired", 1.5),
        ("emergency", 2.2),
        ("critical", 1.8),
        ("halted", 2.0),
        ("dead", 2.0),
        ("zero purchases", 2.4),
    ),
    "High": (
        ("suspension", 2.2),
        ("eviction", 2.0),
        ("tomorrow", 1.8),
        ("deadline", 1.8),
        ("blocking", 1.7),
        ("blocked", 1.5),
        ("workaround", 1.8),
        ("password fallback", 2.0),
        ("sla breach", 2.0),
        ("escalation", 1.6),
        ("timing out", 1.8),
        ("slowdown", 1.8),
        ("20-second", 2.0),
        ("15+ second", 2.0),
        ("duplicate", 1.5),
        ("failed", 1.4),
        ("failing", 1.4),
        ("credit card", 1.4),
        ("audit", 1.5),
        ("launch", 1.4),
        ("backlog", 1.6),
    ),
    "Medium": (
        ("next month", 1.8),
        ("next quarter", 1.8),
        ("next week", 1.6),
        ("this week", 1.5),
        ("before next", 1.8),
        ("minor", 1.3),
        ("quirk", 1.8),
        ("annoyance", 2.0),
        ("timezone", 1.7),
        ("pagination", 1.6),
        ("clarify", 1.6),
        ("signature", 1.4),
        ("signature payload", 1.8),
        ("mailbox", 1.8),
        ("billing email", 1.8),
        ("tax exemption", 1.8),
        ("tax-exempt", 1.8),
        ("promote", 1.5),
        ("single agent", 1.8),
        ("single user", 1.8),
        ("works fine", 1.8),
        ("routine recordkeeping", 1.8),
    ),
    "Low": (
        ("no rush", 2.2),
        ("no deadline", 2.2),
        ("nice-to-have", 2.4),
        ("cosmetic", 2.4),
        ("typo", 2.4),
        ("zero functional impact", 2.4),
        ("purely cosmetic", 2.4),
        ("feature idea", 2.0),
        ("feature suggestion", 2.0),
        ("wish-list", 2.2),
        ("dark mode", 2.0),
        ("theme colors", 2.0),
        ("operating hours", 2.0),
        ("coverage hours", 2.0),
        ("soc 2", 1.8),
        ("iso 27001", 2.0),
        ("vpat", 2.0),
        ("documentation", 1.6),
        ("user guides", 1.8),
        ("handbook", 1.8),
        ("roadmap", 2.0),
        ("newsletter", 2.0),
        ("optional", 1.4),
        ("future", 1.4),
        ("whenever convenient", 2.2),
        ("introductory walkthrough", 2.0),
        ("product tour", 2.0),
    ),
}


def _normalize_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", (value or "").strip())


def _clamp_unit_float(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(1.0, float(value))), 4)


def validate_priority_training_samples(
    samples: Sequence[TextPrioritySample],
    *,
    min_samples_per_class: int = 5,
) -> dict[str, int]:
    """Validate that priority samples cover all 4 classes above min_samples_per_class."""
    if min_samples_per_class < 2:
        raise ValueError("min_samples_per_class must be at least 2.")
    if not samples:
        raise InsufficientTrainingDataError("Priority training dataset is empty.")

    counts: Counter[str] = Counter()
    for idx, sample in enumerate(samples):
        priority = str(sample.priority).strip()
        if priority not in _SUPPORTED_PRIORITY_SET:
            raise InsufficientTrainingDataError(
                f"Sample {idx} has unsupported priority {priority!r}."
            )
        title = _normalize_whitespace(sample.title)
        description = _normalize_whitespace(sample.description)
        if not title and not description:
            raise InsufficientTrainingDataError(
                f"Sample {idx} has empty title and description."
            )
        counts[priority] += 1

    missing_or_small = [
        f"{prio} ({counts.get(prio, 0)} < {min_samples_per_class})"
        for prio in SUPPORTED_PRIORITIES
        if counts.get(prio, 0) < min_samples_per_class
    ]
    if missing_or_small:
        raise InsufficientTrainingDataError(
            "Insufficient labeled samples for priorities: " + ", ".join(missing_or_small)
        )
    return {prio: counts[prio] for prio in SUPPORTED_PRIORITIES}


def _score_priority_keyword_patterns(title: str, description: str) -> dict[str, float]:
    """Compute weighted deterministic keyword match scores per supported priority."""
    norm_title = _normalize_whitespace(title).lower()
    norm_desc = _normalize_whitespace(description).lower()
    title_tokens = set(_TOKEN_RE.findall(norm_title))
    desc_tokens = set(_TOKEN_RE.findall(norm_desc))

    scores: dict[str, float] = {prio: 0.0 for prio in SUPPORTED_PRIORITIES}
    for priority, patterns in _PRIORITY_KEYWORD_PATTERNS.items():
        total = 0.0
        for phrase, weight in patterns:
            if " " in phrase or "-" in phrase or "+" in phrase:
                in_title = phrase in norm_title
                in_desc = phrase in norm_desc
            else:
                in_title = phrase in title_tokens
                in_desc = phrase in desc_tokens
            if in_title:
                total += weight * 1.5
            if in_desc:
                total += weight
        scores[priority] = total
    return scores


def classify_priority_with_keyword_rules(
    title: str,
    description: str,
    *,
    fallback_reason: str = "keyword_fallback",
) -> PriorityPrediction:
    """Predict priority deterministically via keywords, defaulting to conservative Medium."""
    scores = _score_priority_keyword_patterns(title, description)
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    best_priority, best_score = ranked[0]
    runner_up_score = ranked[1][1] if len(ranked) > 1 else 0.0

    if best_score < 1.5 or (best_score - runner_up_score) < 0.75:
        return PriorityPrediction(
            predicted_priority="Medium",
            confidence=_DEFAULT_CONSERVATIVE_MEDIUM_CONFIDENCE,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=True,
            fallback_reason=fallback_reason,
        )

    conservative_score = _clamp_unit_float(min(0.70, 0.35 + (best_score - 1.5) * 0.06))
    return PriorityPrediction(
        predicted_priority=best_priority,
        confidence=conservative_score,
        source=SOURCE_FALLBACK_RULES,
        is_low_confidence=conservative_score < 0.50,
        fallback_reason=fallback_reason,
    )


class TfidfPriorityClassifier:
    """In-memory scikit-learn TF-IDF + LogisticRegression priority classifier with fallback."""

    def __init__(self) -> None:
        self._pipeline: Pipeline | None = None
        self._is_fitted: bool = False
        self._class_counts: dict[str, int] = {}

    @property
    def is_fitted(self) -> bool:
        """Return whether the underlying ML priority pipeline is trained and ready."""
        return self._is_fitted and self._pipeline is not None

    @property
    def class_counts(self) -> dict[str, int]:
        """Return per-priority sample counts used during the last successful fit."""
        return dict(self._class_counts)

    def fit(
        self,
        samples: Sequence[TextPrioritySample],
        *,
        min_samples_per_class: int = 5,
    ) -> TfidfPriorityClassifier:
        """Validate labeled samples and train the TF-IDF + LogisticRegression priority pipeline."""
        counts = validate_priority_training_samples(
            samples,
            min_samples_per_class=min_samples_per_class,
        )
        texts = [combine_ticket_text(s.title, s.description) for s in samples]
        labels = [str(s.priority).strip() for s in samples]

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
        min_confidence: float = 0.40,
        min_margin: float = 0.08,
    ) -> PriorityPrediction:
        """Predict priority via ML if confident, else deterministic keyword/Medium fallback."""
        clean_title = _normalize_whitespace(title)
        clean_desc = _normalize_whitespace(description)
        if not clean_title and not clean_desc:
            return PriorityPrediction(
                predicted_priority="Medium",
                confidence=_DEFAULT_CONSERVATIVE_MEDIUM_CONFIDENCE,
                source=SOURCE_FALLBACK_RULES,
                is_low_confidence=True,
                fallback_reason="empty_input",
            )

        if not self.is_fitted or self._pipeline is None:
            return classify_priority_with_keyword_rules(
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
                "ML priority inference failed (%s); falling back to keyword rules.",
                type(exc).__name__,
            )
            return classify_priority_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="ml_inference_error",
            )

        if len(classes) == 0 or len(probs) != len(classes):
            return classify_priority_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="invalid_model_output",
            )

        paired = sorted(
            ((str(prio), float(prob)) for prio, prob in zip(classes, probs, strict=True)),
            key=lambda item: item[1],
            reverse=True,
        )
        top_priority, raw_top_score = paired[0]
        raw_second_score = paired[1][1] if len(paired) > 1 else 0.0

        if not math.isfinite(raw_top_score) or not math.isfinite(raw_second_score):
            return classify_priority_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="non_finite_model_score",
            )

        # Note: LogisticRegression predict_proba outputs are heuristic uncalibrated scores.
        top_score = _clamp_unit_float(raw_top_score)
        margin = max(0.0, raw_top_score - raw_second_score)

        if (
            top_priority not in _SUPPORTED_PRIORITY_SET
            or top_score < min_confidence
            or margin < min_margin
        ):
            return classify_priority_with_keyword_rules(
                clean_title,
                clean_desc,
                fallback_reason="low_confidence_or_margin",
            )

        return PriorityPrediction(
            predicted_priority=top_priority,
            confidence=top_score,
            source=SOURCE_ML_MODEL,
            is_low_confidence=False,
            fallback_reason=None,
        )

    def evaluate_raw_ml(
        self,
        samples: Sequence[TextPrioritySample],
    ) -> PriorityEvaluationMetrics:
        """Evaluate raw TF-IDF + LogisticRegression predictions on held-out priority samples."""
        if not self.is_fitted or self._pipeline is None:
            raise RuntimeError("Priority classifier must be fitted before evaluation.")
        texts = [combine_ticket_text(s.title, s.description) for s in samples]
        y_true = [str(s.priority).strip() for s in samples]
        y_pred = [str(label) for label in self._pipeline.predict(texts)]
        return evaluate_priority_predictions(y_true, y_pred)

    def evaluate_with_fallback(
        self,
        samples: Sequence[TextPrioritySample],
        *,
        min_confidence: float = 0.40,
        min_margin: float = 0.08,
    ) -> PriorityEvaluationMetrics:
        """Evaluate full priority inference path (ML gating + fallback) on held-out samples."""
        y_true = [str(s.priority).strip() for s in samples]
        y_pred = [
            self.predict(
                s.title,
                s.description,
                min_confidence=min_confidence,
                min_margin=min_margin,
            ).predicted_priority
            for s in samples
        ]
        return evaluate_priority_predictions(y_true, y_pred)


def evaluate_priority_predictions(
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> PriorityEvaluationMetrics:
    """Compute accuracy, macro F1, per-class metrics, and 4x4 confusion matrix."""
    if not y_true or len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must be non-empty sequences of equal length.")

    labels = list(SUPPORTED_PRIORITIES)
    overall_accuracy = float(accuracy_score(y_true, y_pred))
    macro_f1 = float(
        f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)
    )
    precisions, recalls, f1s, supports = precision_recall_fscore_support(
        y_true,
        y_pred,
        labels=labels,
        average=None,
        zero_division=0,
    )
    matrix = confusion_matrix(y_true, y_pred, labels=labels)

    per_priority: dict[str, PerPriorityMetrics] = {}
    for idx, prio in enumerate(SUPPORTED_PRIORITIES):
        per_priority[prio] = PerPriorityMetrics(
            precision=round(float(precisions[idx]), 4),
            recall=round(float(recalls[idx]), 4),
            f1=round(float(f1s[idx]), 4),
            support=int(supports[idx]),
        )

    return PriorityEvaluationMetrics(
        accuracy=round(overall_accuracy, 4),
        macro_f1=round(macro_f1, 4),
        sample_count=len(y_true),
        labels=SUPPORTED_PRIORITIES,
        confusion_matrix=tuple(tuple(int(cell) for cell in row) for row in matrix),
        per_priority=per_priority,
    )
