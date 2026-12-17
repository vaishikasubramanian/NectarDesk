"""Unit and held-out evaluation tests for Stage AI-2.3 ticket sentiment & urgency analysis."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

import pytest

from app.ai.category_classifier import (
    SOURCE_FALLBACK_RULES,
    SOURCE_ML_MODEL,
    InsufficientTrainingDataError,
)
from app.ai.datasets import (
    LabeledSentimentSample,
    load_sentiment_eval_dataset,
    load_sentiment_seed_dataset,
    normalize_sample_text,
)
from app.ai.sentiment_analyzer import (
    SUPPORTED_SENTIMENTS,
    TfidfSentimentAnalyzer,
    classify_sentiment_with_rules,
    detect_urgency_signals,
    validate_sentiment_training_samples,
)
from app.ai.service import (
    SentimentAnalysisService,
    get_sentiment_ai_service,
    reset_sentiment_ai_service,
)
from app.core.config import Settings

TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(**overrides: object) -> Settings:
    """Create isolated Settings without touching .env or database connections."""
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "AI_SENTIMENT_ENABLED": True,
        "AI_SENTIMENT_MIN_CONFIDENCE": 0.35,
        "AI_SENTIMENT_MIN_MARGIN": 0.05,
        "AI_SENTIMENT_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_sentiment_analyzer_has_no_web_or_database_imports() -> None:
    """Verify sentiment_analyzer.py stays independent of FastAPI, SQLAlchemy, and models."""
    analyzer_path = (
        Path(__file__).resolve().parents[1] / "app" / "ai" / "sentiment_analyzer.py"
    )
    tree = ast.parse(analyzer_path.read_text(encoding="utf-8"))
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


def test_sentiment_seed_and_held_out_datasets_are_balanced_and_non_overlapping() -> None:
    """Validate 4-class sentiment balance, coverage, and zero exact/near-duplicate leakage."""
    seed = load_sentiment_seed_dataset()
    eval_set = load_sentiment_eval_dataset()

    seed_counts = validate_sentiment_training_samples(seed, min_samples_per_class=10)
    eval_counts = validate_sentiment_training_samples(eval_set, min_samples_per_class=5)
    assert set(seed_counts.keys()) == set(SUPPORTED_SENTIMENTS)
    assert set(eval_counts.keys()) == set(SUPPORTED_SENTIMENTS)
    assert len(set(seed_counts.values())) == 1
    assert len(set(eval_counts.values())) == 1

    seed_norms = {normalize_sample_text(sample.text, "") for sample in seed}
    eval_norms = {normalize_sample_text(sample.text, "") for sample in eval_set}
    assert seed_norms.isdisjoint(eval_norms), "Held-out dataset leaked exact seed text."

    for e in eval_set:
        e_tokens = set(normalize_sample_text(e.text, "").split())
        for s in seed:
            s_tokens = set(normalize_sample_text(s.text, "").split())
            union = e_tokens | s_tokens
            sim = len(e_tokens & s_tokens) / len(union) if union else 0.0
            assert sim < 0.45, (
                f"Excessive token overlap ({sim:.2f}) between eval {e.text!r} and seed {s.text!r}"
            )


def test_sentiment_held_out_evaluation_and_confusion_matrix() -> None:
    """Train on seed corpus, evaluate held-out benchmark, and log 4x4 confusion matrix."""
    seed = load_sentiment_seed_dataset()
    eval_set = load_sentiment_eval_dataset()
    analyzer = TfidfSentimentAnalyzer().fit(seed, min_samples_per_class=5)

    raw_metrics = analyzer.evaluate_raw_ml(eval_set)
    full_metrics = analyzer.evaluate_with_fallback(
        eval_set,
        min_confidence=0.35,
        min_margin=0.05,
    )

    print(
        f"\n[Stage AI-2.3 Sentiment Evaluation] Seed={len(seed)} samples, "
        f"Held-out={len(eval_set)} samples"
    )
    print(
        "Note: confidence/polarity scores are uncalibrated heuristics; "
        "held-out metrics measure curated benchmark behavior only."
    )
    print(
        f"Raw ML   -> Accuracy: {raw_metrics.accuracy:.4f}, "
        f"Macro F1: {raw_metrics.macro_f1:.4f}"
    )
    print("Per-sentiment metrics (Raw ML):")
    for label in SUPPORTED_SENTIMENTS:
        m = raw_metrics.per_sentiment[label]
        print(
            f"  {label:<8} P={m.precision:.4f} R={m.recall:.4f} "
            f"F1={m.f1:.4f} (support={m.support})"
        )
    print("Raw ML 4x4 Confusion Matrix (rows=true, cols=pred; order=Positive,Neutral,Negative,Angry):")
    for idx, label in enumerate(raw_metrics.labels):
        print(f"  {label:<8} {list(raw_metrics.confusion_matrix[idx])}")

    print(
        f"ML+Rules -> Accuracy: {full_metrics.accuracy:.4f}, "
        f"Macro F1: {full_metrics.macro_f1:.4f}"
    )
    print("Per-sentiment metrics (ML+Rules):")
    for label in SUPPORTED_SENTIMENTS:
        m = full_metrics.per_sentiment[label]
        print(
            f"  {label:<8} P={m.precision:.4f} R={m.recall:.4f} "
            f"F1={m.f1:.4f} (support={m.support})"
        )
    print("ML+Rules 4x4 Confusion Matrix (rows=true, cols=pred; order=Positive,Neutral,Negative,Angry):")
    for idx, label in enumerate(full_metrics.labels):
        print(f"  {label:<8} {list(full_metrics.confusion_matrix[idx])}")

    assert raw_metrics.sample_count == len(eval_set)
    assert full_metrics.accuracy >= 0.70
    assert full_metrics.macro_f1 >= 0.70
    for label in SUPPORTED_SENTIMENTS:
        assert full_metrics.per_sentiment[label].recall > 0.0

    for sample in eval_set:
        pred = analyzer.predict(sample.text)
        assert pred.sentiment_label in SUPPORTED_SENTIMENTS
        assert -1.0 <= pred.sentiment_score <= 1.0


def test_urgency_signal_detection_and_technical_acronyms() -> None:
    """Urgency phrases trigger urgency flag; routine technical acronyms must not."""
    assert detect_urgency_signals("Production outage right now! Escalate immediately!") is True
    assert detect_urgency_signals("This is unacceptable, we may take legal action ASAP.") is True
    assert detect_urgency_signals("Still broken again after three tickets!!") is True

    # Routine technical acronyms and calm disclaimers must NOT falsely trigger urgency.
    assert (
        detect_urgency_signals(
            "API returned JSON over HTTP using SSO JWT with PDF and CSV exports on UTC SLA."
        )
        is False
    )
    assert (
        detect_urgency_signals(
            "Not urgent and no rush at all, just asking about CRM RBAC roles."
        )
        is False
    )


def test_negation_short_and_ambiguous_neutral_fallbacks() -> None:
    """Negated positives, support defects, Angry escalations, and calm idioms behave distinctly."""
    empty_pred = classify_sentiment_with_rules("   ")
    assert empty_pred.sentiment_label == "Neutral"
    assert empty_pred.sentiment_score == 0.0
    assert empty_pred.is_urgent_or_angry is False
    assert empty_pred.source == SOURCE_FALLBACK_RULES
    assert empty_pred.is_low_confidence is True

    # Support-ticket technical failures should map to Negative dissatisfaction, NOT Angry escalation.
    for failure_text in (
        "Dashboard queries keep timing out after 20 seconds.",
        "Round-robin routing stopped assigning tickets, leaving a backlog.",
        "Pagination drops ticket records and causes missed work.",
        "Exported CSV timestamps still drift and show a timezone mismatch.",
        "Customer report shows user account locked out during SSO setup.",
    ):
        tech_pred = classify_sentiment_with_rules(failure_text)
        assert tech_pred.sentiment_label == "Negative", f"Expected Negative for {failure_text!r}"
        assert tech_pred.sentiment_score < 0.0
        assert tech_pred.is_urgent_or_angry is False

    # True Angry escalation expressions trigger Angry & is_urgent_or_angry=True.
    for angry_text in (
        "Worst outage handling imaginable!! Customers blasted our phones!",
        "Are you serious?! Our organization is locked out again and nobody answered!",
    ):
        angry_pred = classify_sentiment_with_rules(angry_text)
        assert angry_pred.sentiment_label == "Angry"
        assert angry_pred.is_urgent_or_angry is True

    negated = classify_sentiment_with_rules("Not happy with this update, it is not working.")
    assert negated.sentiment_label in {"Negative", "Angry"}
    assert negated.sentiment_score < 0.0

    idiom = classify_sentiment_with_rules("No problem at all, thank you for the quick help!")
    assert idiom.sentiment_label == "Positive"
    assert idiom.sentiment_score > 0.0
    assert idiom.is_urgent_or_angry is False

    seed = load_sentiment_seed_dataset()
    analyzer = TfidfSentimentAnalyzer().fit(seed)
    short_pred = analyzer.predict("Not good")
    assert short_pred.source == SOURCE_FALLBACK_RULES
    assert short_pred.sentiment_label == "Negative"

    ambiguous = analyzer.predict("Hello there, checking ticket reference 4412.")
    assert ambiguous.sentiment_label == "Neutral"
    assert -0.25 <= ambiguous.sentiment_score <= 0.25


def test_sentiment_service_handles_disabled_insufficient_broken_and_concurrent() -> None:
    """Verify disabled toggle, small corpus rejection, broken pipeline fallback, and concurrency."""
    # Disabled toggle uses rule fallback safely.
    disabled_service = SentimentAnalysisService(settings=_make_settings(AI_SENTIMENT_ENABLED=False))
    assert disabled_service.initialize() is False
    assert disabled_service.ml_ready is False
    assert disabled_service.last_init_error == "ai_sentiment_disabled"
    pred = disabled_service.analyze_text("Everything is completely broken and urgent ASAP!")
    assert pred.source == SOURCE_FALLBACK_RULES
    assert pred.is_urgent_or_angry is True

    # Insufficient training samples fail safely during fit and initialize.
    tiny = [
        LabeledSentimentSample(text="Great help", sentiment="Positive"),
        LabeledSentimentSample(text="Checking status", sentiment="Neutral"),
    ]
    with pytest.raises(InsufficientTrainingDataError):
        TfidfSentimentAnalyzer().fit(tiny, min_samples_per_class=5)

    tiny_service = SentimentAnalysisService(settings=_make_settings())
    assert tiny_service.initialize(samples=tiny) is False
    assert tiny_service.ml_ready is False
    assert tiny_service.last_init_error == "insufficient_training_data"

    # Active service fallback when underlying pipeline raises unexpectedly.
    service = SentimentAnalysisService(settings=_make_settings())
    assert service.initialize() is True
    assert service.ml_ready is True

    class _BrokenPipeline:
        classes_ = SUPPORTED_SENTIMENTS

        def predict_proba(self, texts: list[str]) -> object:
            raise RuntimeError("Simulated vectorizer failure")

    service._analyzer._pipeline = _BrokenPipeline()  # type: ignore[assignment]
    broken_pred = service.analyze_text("Thank you so much for resolving the issue!")
    assert broken_pred.source == SOURCE_FALLBACK_RULES
    assert broken_pred.sentiment_label == "Positive"

    # Re-initialize cleanly and test concurrent predictions across threads.
    assert service.initialize() is True
    barrier = threading.Barrier(6)

    def _worker(idx: int) -> str:
        barrier.wait(timeout=5.0)
        sample = (
            "Thank you so much for the fast resolution!"
            if idx % 2 == 0
            else "Production outage is completely down, escalate ASAP!"
        )
        result = service.analyze_text(sample)
        assert result.source in {SOURCE_ML_MODEL, SOURCE_FALLBACK_RULES}
        return result.sentiment_label

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, range(6)))
    assert set(results) <= set(SUPPORTED_SENTIMENTS)


def test_sentiment_singleton_lifecycle() -> None:
    """Verify get_sentiment_ai_service and reset_sentiment_ai_service reuse and reset cleanly."""
    reset_sentiment_ai_service()
    s1 = get_sentiment_ai_service()
    s2 = get_sentiment_ai_service()
    assert s1 is s2
    assert s1.ml_ready is True
    reset_sentiment_ai_service()
    s3 = get_sentiment_ai_service()
    assert s3 is not s1
    reset_sentiment_ai_service()
