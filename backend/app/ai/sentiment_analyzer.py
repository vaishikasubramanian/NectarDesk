"""In-memory TF-IDF + LogisticRegression ticket sentiment analyzer and rule fallback.

This module intentionally has zero FastAPI, SQLAlchemy, or database model imports so
sentiment classification, urgency signal detection, evaluation, and deterministic fallback
remain decoupled and testable in isolation.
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
)

logger = logging.getLogger(__name__)

SUPPORTED_SENTIMENTS: tuple[str, ...] = ("Positive", "Neutral", "Negative", "Angry")
_SUPPORTED_SENTIMENT_SET = frozenset(SUPPORTED_SENTIMENTS)

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_RE = re.compile(r"[a-z0-9']+(?:[-_/][a-z0-9']+)*")
_CAPS_WORD_RE = re.compile(r"\b[A-Z]{3,}\b")

# Common uppercase technical acronyms that must NEVER trigger caps-based urgency signals.
_SAFE_TECH_ACRONYMS = frozenset(
    {
        "API",
        "HTTP",
        "HTTPS",
        "JSON",
        "XML",
        "CSV",
        "PDF",
        "LOG",
        "TXT",
        "SSO",
        "JWT",
        "SQL",
        "SLA",
        "UTC",
        "URL",
        "URI",
        "DNS",
        "TLS",
        "SSL",
        "MFA",
        "OTP",
        "VPN",
        "CPU",
        "RAM",
        "SDK",
        "CLI",
        "RBAC",
        "CRM",
        "ERP",
        "SOC",
        "ISO",
        "VAT",
        "EIN",
        "GET",
        "POST",
        "PATCH",
        "PUT",
        "DELETE",
        "OK",
        "USA",
        "EST",
        "PST",
    }
)

_URGENCY_CAPS_WORDS = frozenset(
    {
        "URGENT",
        "URGENTLY",
        "ASAP",
        "OUTAGE",
        "DOWN",
        "BROKEN",
        "CRITICAL",
        "EMERGENCY",
        "UNACCEPTABLE",
        "FURIOUS",
        "ESCALATE",
        "BLOCKED",
        "IMMEDIATELY",
    }
)

_NEGATION_WORDS = frozenset(
    {
        "not",
        "no",
        "never",
        "neither",
        "nor",
        "cannot",
        "can't",
        "cant",
        "won't",
        "wont",
        "don't",
        "dont",
        "didn't",
        "didnt",
        "isn't",
        "isnt",
        "aren't",
        "arent",
        "wasn't",
        "wasnt",
        "weren't",
        "werent",
        "doesn't",
        "doesnt",
        "haven't",
        "havent",
        "hasn't",
        "hasnt",
        "hardly",
        "barely",
    }
)

_CALM_NEGATED_URGENCY_PHRASES: tuple[str, ...] = (
    "not urgent",
    "no rush",
    "not a rush",
    "no hurry",
    "not blocking",
    "no outage",
    "not an emergency",
    "whenever convenient",
    "not critical",
)

_URGENCY_PHRASES: tuple[str, ...] = (
    "urgent",
    "urgently",
    "asap",
    "immediately",
    "right now",
    "furious",
    "outraged",
    "unacceptable",
    "incompetent",
    "useless",
    "completely down",
    "total outage",
    "major outage",
    "production outage",
    "production is down",
    "service is down",
    "outage",
    "escalate",
    "escalation",
    "legal action",
    "lawsuit",
    "chargeback",
    "cancel our contract",
    "cancel our subscription",
    "canceling our account",
    "missed sla",
    "sla breach",
    "breached sla",
    "still broken",
    "broken again",
    "totally broken",
    "not working at all",
    "for days without",
    "waiting for hours",
    "repeatedly failed",
    "multiple times",
    "demand a refund",
    "refund immediately",
    "deadline today",
    "losing money",
    "revenue loss",
    "blocked from working",
    "completely blocked",
    "nobody answered",
    "no one answered",
    "locked out again",
    "worst outage",
    "escalate this immediately",
)

_SENTIMENT_LEXICON: dict[str, dict[str, float]] = {
    "Positive": {
        "thank": 1.6,
        "thanks": 1.8,
        "appreciate": 1.8,
        "appreciated": 1.8,
        "grateful": 2.0,
        "good": 1.6,
        "nice": 1.4,
        "great": 1.6,
        "excellent": 2.0,
        "awesome": 2.0,
        "wonderful": 2.0,
        "amazing": 2.0,
        "helpful": 1.7,
        "resolved": 1.6,
        "resolving": 1.4,
        "fixed": 1.4,
        "solved": 1.5,
        "smooth": 1.5,
        "smoothly": 1.7,
        "fast": 1.3,
        "quick": 1.3,
        "impressed": 1.8,
        "happy": 1.8,
        "pleased": 1.8,
        "fantastic": 2.0,
        "worked": 1.4,
        "works": 1.3,
        "love": 1.8,
        "kudos": 2.0,
        "perfect": 1.9,
        "delighted": 2.0,
    },
    "Negative": {
        "issue": 1.0,
        "problem": 1.1,
        "error": 1.2,
        "errors": 1.3,
        "failed": 1.5,
        "fails": 1.5,
        "failing": 1.5,
        "timeout": 1.4,
        "timeouts": 1.5,
        "broken": 1.5,
        "unable": 1.5,
        "stuck": 1.4,
        "slow": 1.3,
        "sluggish": 1.5,
        "confusing": 1.4,
        "confused": 1.3,
        "frustrating": 1.7,
        "frustrated": 1.7,
        "disappointed": 1.8,
        "disappointing": 1.8,
        "incorrect": 1.4,
        "missing": 1.3,
        "missed": 1.4,
        "drops": 1.4,
        "dropped": 1.4,
        "stopped": 1.4,
        "drift": 1.4,
        "drifting": 1.4,
        "mismatch": 1.5,
        "mismatched": 1.5,
        "backlog": 1.5,
        "delay": 1.4,
        "delayed": 1.5,
        "blocked": 1.4,
        "locked": 1.1,
        "trouble": 1.4,
        "bad": 1.5,
        "worse": 1.6,
        "crash": 1.6,
        "crashes": 1.6,
        "crashing": 1.6,
        "glitch": 1.5,
        "glitches": 1.5,
        "unreliable": 1.6,
        "inconsistent": 1.5,
        "rejected": 1.4,
        "duplicate": 1.3,
        "bug": 1.2,
        "unfortunately": 1.2,
        "inconvenient": 1.5,
        "unanswered": 1.5,
    },
    "Angry": {
        "furious": 2.8,
        "outraged": 2.8,
        "angry": 2.5,
        "unacceptable": 2.6,
        "ridiculous": 2.5,
        "terrible": 2.4,
        "horrible": 2.5,
        "awful": 2.4,
        "useless": 2.4,
        "incompetent": 2.6,
        "pathetically": 2.5,
        "pathetic": 2.5,
        "disaster": 2.5,
        "worst": 2.4,
        "blasted": 1.8,
        "escalate": 2.0,
        "lawsuit": 2.7,
        "chargeback": 2.6,
        "cancel": 1.8,
        "refund": 1.6,
        "exhausted": 2.0,
        "ignored": 2.1,
        "fed": 1.2,
        "insane": 2.2,
        "scam": 2.7,
        "fraud": 2.5,
    },
}


class TextSentimentSample(Protocol):
    """Structural protocol for any labeled text sample with sentiment."""

    @property
    def text(self) -> str: ...

    @property
    def sentiment(self) -> str: ...


@dataclass(frozen=True, slots=True)
class SentimentPrediction:
    """Sentiment and urgency prediction from local ML or deterministic rule fallback.

    Note: ``sentiment_score`` is a bounded heuristic polarity score in ``[-1.0, 1.0]``
    derived from classifier probabilities or lexicon balance, not a calibrated statistic.
    """

    sentiment_label: str
    sentiment_score: float
    is_urgent_or_angry: bool
    source: str
    is_low_confidence: bool
    fallback_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PerSentimentMetrics:
    """Precision, recall, F1, and support counts for one sentiment class."""

    precision: float
    recall: float
    f1: float
    support: int


@dataclass(frozen=True, slots=True)
class SentimentEvaluationMetrics:
    """Held-out evaluation report including 4x4 confusion matrix across all sentiments."""

    accuracy: float
    macro_f1: float
    sample_count: int
    labels: tuple[str, ...]
    confusion_matrix: tuple[tuple[int, ...], ...]
    per_sentiment: dict[str, PerSentimentMetrics]


def _normalize_whitespace(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", (value or "").strip())


def _clamp_score(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(-1.0, min(1.0, float(value))), 4)


def _clamp_unit_float(value: float) -> float:
    if not math.isfinite(value):
        return 0.0
    return round(max(0.0, min(1.0, float(value))), 4)


def detect_urgency_signals(text: str) -> bool:
    """Detect explicit urgency, outage, escalation, or angry phrasing without false caps triggers."""
    clean = _normalize_whitespace(text)
    if not clean:
        return False

    lower = clean.lower()
    # Mask explicit calm disclaimers like "not urgent" or "no rush" before scanning.
    masked = lower
    for calm in _CALM_NEGATED_URGENCY_PHRASES:
        masked = masked.replace(calm, " ")

    masked_tokens = set(_TOKEN_RE.findall(masked))
    for phrase in _URGENCY_PHRASES:
        if " " in phrase:
            if phrase in masked:
                return True
        elif phrase in masked_tokens:
            return True

    if "!!" in clean or "?!" in clean or clean.count("!") >= 3:
        return True

    for caps_word in _CAPS_WORD_RE.findall(clean):
        if caps_word in _SAFE_TECH_ACRONYMS:
            continue
        if caps_word in _URGENCY_CAPS_WORDS:
            return True

    return False


def validate_sentiment_training_samples(
    samples: Sequence[TextSentimentSample],
    *,
    min_samples_per_class: int = 5,
) -> dict[str, int]:
    """Validate that sentiment samples cover all 4 classes above min_samples_per_class."""
    if min_samples_per_class < 2:
        raise ValueError("min_samples_per_class must be at least 2.")
    if not samples:
        raise InsufficientTrainingDataError("Sentiment training dataset is empty.")

    counts: Counter[str] = Counter()
    for idx, sample in enumerate(samples):
        label = str(sample.sentiment).strip()
        if label not in _SUPPORTED_SENTIMENT_SET:
            raise InsufficientTrainingDataError(
                f"Sample {idx} has unsupported sentiment {label!r}."
            )
        text = _normalize_whitespace(sample.text)
        if not text:
            raise InsufficientTrainingDataError(f"Sample {idx} has empty text.")
        counts[label] += 1

    missing_or_small = [
        f"{label} ({counts.get(label, 0)} < {min_samples_per_class})"
        for label in SUPPORTED_SENTIMENTS
        if counts.get(label, 0) < min_samples_per_class
    ]
    if missing_or_small:
        raise InsufficientTrainingDataError(
            "Insufficient labeled samples for sentiments: " + ", ".join(missing_or_small)
        )
    return {label: counts[label] for label in SUPPORTED_SENTIMENTS}


def _score_sentiment_lexicon(text: str) -> dict[str, float]:
    """Score Positive, Negative, and Angry signals with local negation awareness."""
    lower = _normalize_whitespace(text).lower()
    tokens = _TOKEN_RE.findall(lower)
    scores: dict[str, float] = {"Positive": 0.0, "Negative": 0.0, "Angry": 0.0}

    negation_window = 0
    for idx, token in enumerate(tokens):
        if token in _NEGATION_WORDS:
            negation_window = 3
            continue

        is_negated = negation_window > 0
        if negation_window > 0:
            negation_window -= 1

        pos_w = _SENTIMENT_LEXICON["Positive"].get(token, 0.0)
        neg_w = _SENTIMENT_LEXICON["Negative"].get(token, 0.0)
        ang_w = _SENTIMENT_LEXICON["Angry"].get(token, 0.0)

        # Idiomatic "no problem" / "not bad" should not score Negative.
        prev = tokens[idx - 1] if idx > 0 else ""
        if is_negated and token in {"problem", "issue", "worries", "bad", "urgent"} and prev in {"no", "not"}:
            scores["Positive"] += 0.6 if token in {"problem", "worries", "bad"} else 0.0
            continue

        if pos_w > 0:
            if is_negated:
                # e.g. "not happy", "not helpful", "doesn't work"
                scores["Negative"] += max(1.2, pos_w * 0.9)
            else:
                scores["Positive"] += pos_w

        if neg_w > 0:
            recent = set(tokens[max(0, idx - 3) : idx])
            if token in {"issue", "problem", "bug", "error"} and recent & {
                "resolved",
                "resolving",
                "fixed",
                "fixing",
                "solved",
                "solving",
            }:
                continue
            if is_negated:
                # Negated negative word reduces negativity rather than strongly inverting it.
                scores["Positive"] += 0.4
            else:
                scores["Negative"] += neg_w

        if ang_w > 0 and not is_negated:
            scores["Angry"] += ang_w

    # Multi-word high-signal negative / angry patterns
    for phrase, weight in (
        ("not working", 1.8),
        ("still broken", 2.0),
        ("timing out", 1.8),
        ("timed out", 1.8),
        ("stopped working", 1.9),
        ("stopped assigning", 1.8),
        ("locked out", 1.7),
        ("out of sync", 1.6),
        ("nobody answered", 2.4),
        ("no one answered", 2.4),
        ("are you serious", 2.0),
        ("worst outage", 2.6),
        ("worst experience", 2.5),
        ("waste of time", 2.4),
        ("fed up", 2.4),
        ("sick of", 2.2),
        ("worst support", 2.6),
        ("no response", 1.8),
        ("nobody responded", 2.2),
    ):
        if phrase in lower:
            if phrase in {
                "nobody answered",
                "no one answered",
                "are you serious",
                "worst outage",
                "worst experience",
                "waste of time",
                "fed up",
                "sick of",
                "worst support",
                "nobody responded",
            }:
                scores["Angry"] += weight
            else:
                scores["Negative"] += weight

    if detect_urgency_signals(text):
        scores["Angry"] += 1.2
        scores["Negative"] += 0.6

    return scores


def classify_sentiment_with_rules(
    text: str,
    *,
    fallback_reason: str = "lexicon_fallback",
) -> SentimentPrediction:
    """Deterministically predict sentiment + urgency via negation-aware lexicon rules."""
    clean = _normalize_whitespace(text)
    if not clean:
        return SentimentPrediction(
            sentiment_label="Neutral",
            sentiment_score=0.0,
            is_urgent_or_angry=False,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=True,
            fallback_reason="empty_input",
        )

    scores = _score_sentiment_lexicon(clean)
    pos = scores["Positive"]
    neg = scores["Negative"]
    ang = scores["Angry"]
    urgent = detect_urgency_signals(clean)

    if ang >= 2.2 and ang >= pos:
        score = _clamp_score(-min(0.95, 0.70 + (ang - 2.2) * 0.08))
        return SentimentPrediction(
            sentiment_label="Angry",
            sentiment_score=score,
            is_urgent_or_angry=True,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=ang < 3.0,
            fallback_reason=fallback_reason,
        )

    negative_total = neg + ang * 0.8
    if pos >= 1.3 and (pos - negative_total) >= 0.8:
        score = _clamp_score(min(0.90, 0.30 + pos * 0.14))
        return SentimentPrediction(
            sentiment_label="Positive",
            sentiment_score=score,
            is_urgent_or_angry=urgent,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=pos < 2.2,
            fallback_reason=fallback_reason,
        )

    if negative_total >= 1.2 and (negative_total - pos) >= 0.6:
        score = _clamp_score(-min(0.68, 0.25 + negative_total * 0.11))
        return SentimentPrediction(
            sentiment_label="Negative",
            sentiment_score=score,
            is_urgent_or_angry=urgent,
            source=SOURCE_FALLBACK_RULES,
            is_low_confidence=negative_total < 2.0,
            fallback_reason=fallback_reason,
        )

    return SentimentPrediction(
        sentiment_label="Neutral",
        sentiment_score=0.0,
        is_urgent_or_angry=urgent,
        source=SOURCE_FALLBACK_RULES,
        is_low_confidence=True,
        fallback_reason=fallback_reason,
    )


def _compute_signed_polarity_score(
    prob_by_label: dict[str, float],
    predicted_label: str,
) -> float:
    """Map class probabilities into a consistent heuristic polarity score in [-1.0, 1.0]."""
    raw = (
        prob_by_label.get("Positive", 0.0) * 1.0
        + prob_by_label.get("Neutral", 0.0) * 0.0
        + prob_by_label.get("Negative", 0.0) * -0.6
        + prob_by_label.get("Angry", 0.0) * -1.0
    )
    if predicted_label == "Positive":
        raw = max(0.20, raw)
    elif predicted_label == "Neutral":
        raw = max(-0.20, min(0.20, raw))
    elif predicted_label == "Negative":
        raw = min(-0.20, max(-0.75, raw))
    elif predicted_label == "Angry":
        raw = min(-0.55, raw)
    return _clamp_score(raw)


class TfidfSentimentAnalyzer:
    """In-memory scikit-learn TF-IDF + LogisticRegression sentiment analyzer with fallback."""

    def __init__(self) -> None:
        self._pipeline: Pipeline | None = None
        self._is_fitted: bool = False
        self._class_counts: dict[str, int] = {}

    @property
    def is_fitted(self) -> bool:
        """Return whether the underlying ML sentiment pipeline is trained and ready."""
        return self._is_fitted and self._pipeline is not None

    @property
    def class_counts(self) -> dict[str, int]:
        """Return per-sentiment sample counts used during the last successful fit."""
        return dict(self._class_counts)

    def fit(
        self,
        samples: Sequence[TextSentimentSample],
        *,
        min_samples_per_class: int = 5,
    ) -> TfidfSentimentAnalyzer:
        """Validate labeled samples and train the TF-IDF + LogisticRegression sentiment pipeline."""
        counts = validate_sentiment_training_samples(
            samples,
            min_samples_per_class=min_samples_per_class,
        )
        texts = [_normalize_whitespace(s.text) for s in samples]
        labels = [str(s.sentiment).strip() for s in samples]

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
                        alpha=1.0 / 3.0,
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
        text: str,
        *,
        min_confidence: float = 0.35,
        min_margin: float = 0.05,
    ) -> SentimentPrediction:
        """Predict sentiment & urgency via ML when confident, else deterministic rules."""
        clean = _normalize_whitespace(text)
        if not clean:
            return classify_sentiment_with_rules("", fallback_reason="empty_input")

        if not self.is_fitted or self._pipeline is None:
            return classify_sentiment_with_rules(clean, fallback_reason="model_unavailable")

        tokens = _TOKEN_RE.findall(clean.lower())
        if len(tokens) < 3:
            return classify_sentiment_with_rules(clean, fallback_reason="short_input")

        # Explicit negated phrases like "not working" or "not happy" override pure bag-of-words ML
        # only when negation + lexicon fallback clearly contradicts Positive.
        try:
            probs = self._pipeline.predict_proba([clean])[0]
            classes = list(self._pipeline.classes_)
        except Exception as exc:
            logger.warning(
                "ML sentiment inference failed (%s); falling back to lexicon rules.",
                type(exc).__name__,
            )
            return classify_sentiment_with_rules(clean, fallback_reason="ml_inference_error")

        if len(classes) == 0 or len(probs) != len(classes):
            return classify_sentiment_with_rules(clean, fallback_reason="invalid_model_output")

        paired = sorted(
            ((str(lbl), float(prob)) for lbl, prob in zip(classes, probs, strict=True)),
            key=lambda item: item[1],
            reverse=True,
        )
        top_label, raw_top_prob = paired[0]
        raw_second_prob = paired[1][1] if len(paired) > 1 else 0.0

        if not math.isfinite(raw_top_prob) or not math.isfinite(raw_second_prob):
            return classify_sentiment_with_rules(clean, fallback_reason="non_finite_model_score")

        top_prob = _clamp_unit_float(raw_top_prob)
        margin = max(0.0, raw_top_prob - raw_second_prob)

        if (
            top_label not in _SUPPORTED_SENTIMENT_SET
            or top_prob < min_confidence
            or margin < min_margin
        ):
            return classify_sentiment_with_rules(
                clean,
                fallback_reason="low_confidence_or_margin",
            )

        prob_by_label = {str(lbl): float(prob) for lbl, prob in zip(classes, probs, strict=True)}
        # Safeguard against negated positive words fooling unigram/bigram TF-IDF (e.g. "not happy at all").
        if top_label == "Positive" and any(neg in tokens for neg in _NEGATION_WORDS):
            rule_check = classify_sentiment_with_rules(clean, fallback_reason="negation_guard")
            if rule_check.sentiment_label in {"Negative", "Angry"}:
                return rule_check

        signed_score = _compute_signed_polarity_score(prob_by_label, top_label)
        urgent = (top_label == "Angry") or detect_urgency_signals(clean)
        return SentimentPrediction(
            sentiment_label=top_label,
            sentiment_score=signed_score,
            is_urgent_or_angry=urgent,
            source=SOURCE_ML_MODEL,
            is_low_confidence=False,
            fallback_reason=None,
        )

    def evaluate_raw_ml(
        self,
        samples: Sequence[TextSentimentSample],
    ) -> SentimentEvaluationMetrics:
        """Evaluate raw TF-IDF + LogisticRegression predictions on held-out sentiment samples."""
        if not self.is_fitted or self._pipeline is None:
            raise RuntimeError("Sentiment analyzer must be fitted before evaluation.")
        texts = [_normalize_whitespace(s.text) for s in samples]
        y_true = [str(s.sentiment).strip() for s in samples]
        y_pred = [str(label) for label in self._pipeline.predict(texts)]
        return evaluate_sentiment_predictions(y_true, y_pred)

    def evaluate_with_fallback(
        self,
        samples: Sequence[TextSentimentSample],
        *,
        min_confidence: float = 0.35,
        min_margin: float = 0.05,
    ) -> SentimentEvaluationMetrics:
        """Evaluate full sentiment inference path (ML gating + rule fallback) on held-out samples."""
        y_true = [str(s.sentiment).strip() for s in samples]
        y_pred = [
            self.predict(
                s.text,
                min_confidence=min_confidence,
                min_margin=min_margin,
            ).sentiment_label
            for s in samples
        ]
        return evaluate_sentiment_predictions(y_true, y_pred)


def evaluate_sentiment_predictions(
    y_true: Sequence[str],
    y_pred: Sequence[str],
) -> SentimentEvaluationMetrics:
    """Compute accuracy, macro F1, per-class metrics, and 4x4 confusion matrix."""
    if not y_true or len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must be non-empty sequences of equal length.")

    labels = list(SUPPORTED_SENTIMENTS)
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

    per_sentiment: dict[str, PerSentimentMetrics] = {}
    for idx, label in enumerate(SUPPORTED_SENTIMENTS):
        per_sentiment[label] = PerSentimentMetrics(
            precision=round(float(precisions[idx]), 4),
            recall=round(float(recalls[idx]), 4),
            f1=round(float(f1s[idx]), 4),
            support=int(supports[idx]),
        )

    return SentimentEvaluationMetrics(
        accuracy=round(overall_accuracy, 4),
        macro_f1=round(macro_f1, 4),
        sample_count=len(y_true),
        labels=SUPPORTED_SENTIMENTS,
        confusion_matrix=tuple(tuple(int(cell) for cell in row) for row in matrix),
        per_sentiment=per_sentiment,
    )
