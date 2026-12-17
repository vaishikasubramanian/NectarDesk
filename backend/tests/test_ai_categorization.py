"""Unit and held-out evaluation tests for Stage AI-1.1 ticket categorization."""

from __future__ import annotations

import ast
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading

import pytest

from app.ai.category_classifier import (
    SOURCE_FALLBACK_RULES,
    SOURCE_ML_MODEL,
    SUPPORTED_CATEGORIES,
    InsufficientTrainingDataError,
    TfidfCategoryClassifier,
    classify_with_keyword_rules,
    validate_training_samples,
)
from app.ai.datasets import (
    LabeledTicketSample,
    load_eval_dataset,
    load_seed_dataset,
    normalize_sample_text,
    token_jaccard_similarity,
)
from app.ai.service import (
    CategoryClassificationService,
    get_category_ai_service,
    reset_category_ai_service,
)
from app.core.config import Settings

TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(**overrides: object) -> Settings:
    """Create isolated Settings without touching .env or database connections."""
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "AI_CATEGORIZATION_ENABLED": True,
        "AI_CATEGORY_MIN_CONFIDENCE": 0.35,
        "AI_CATEGORY_MIN_MARGIN": 0.08,
        "AI_CATEGORY_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_category_classifier_has_no_web_or_database_imports() -> None:
    """Verify category_classifier.py stays independent of FastAPI, SQLAlchemy, and models."""
    classifier_path = (
        Path(__file__).resolve().parents[1] / "app" / "ai" / "category_classifier.py"
    )
    tree = ast.parse(classifier_path.read_text(encoding="utf-8"))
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


def test_seed_and_held_out_datasets_are_valid_and_non_overlapping() -> None:
    """Validate category coverage, counts, and zero exact/near-duplicate leakage across splits."""
    seed = load_seed_dataset()
    eval_set = load_eval_dataset()

    seed_counts = validate_training_samples(seed, min_samples_per_class=10)
    eval_counts = validate_training_samples(eval_set, min_samples_per_class=5)
    assert set(seed_counts.keys()) == set(SUPPORTED_CATEGORIES)
    assert set(eval_counts.keys()) == set(SUPPORTED_CATEGORIES)

    # Check zero internal duplicates within seed and eval sets.
    seed_norm = [normalize_sample_text(s.title, s.description) for s in seed]
    eval_norm = [normalize_sample_text(s.title, s.description) for s in eval_set]
    assert len(set(seed_norm)) == len(seed_norm)
    assert len(set(eval_norm)) == len(eval_norm)

    # Ensure zero exact or near-duplicate examples between training and held-out sets.
    assert set(seed_norm).isdisjoint(set(eval_norm))
    for train_item in seed:
        for eval_item in eval_set:
            similarity = token_jaccard_similarity(train_item, eval_item)
            assert similarity < 0.45, (
                f"Near-duplicate leak (jaccard={similarity:.3f}): "
                f"{train_item.title!r} vs {eval_item.title!r}"
            )


def test_model_training_and_held_out_evaluation_report() -> None:
    """Train exclusively on seed dataset and measure accuracy, macro F1, and per-class metrics."""
    seed = load_seed_dataset()
    eval_set = load_eval_dataset()

    clf = TfidfCategoryClassifier().fit(seed, min_samples_per_class=5)
    assert clf.is_fitted is True
    assert clf.class_counts == dict(Counter(s.category for s in seed))

    raw_metrics = clf.evaluate_raw_ml(eval_set)
    gated_metrics = clf.evaluate_with_fallback(
        eval_set,
        min_confidence=0.35,
        min_margin=0.08,
    )

    print(
        f"\n[Stage AI-1.1 Held-Out Raw ML] n={raw_metrics.sample_count} "
        f"accuracy={raw_metrics.accuracy:.4f} macro_f1={raw_metrics.macro_f1:.4f}"
    )
    for cat in SUPPORTED_CATEGORIES:
        m = raw_metrics.per_category[cat]
        print(
            f"  {cat:<16} P={m.precision:.4f} R={m.recall:.4f} F1={m.f1:.4f} (n={m.support})"
        )

    print(
        f"[Stage AI-1.1 Held-Out ML+Fallback] n={gated_metrics.sample_count} "
        f"accuracy={gated_metrics.accuracy:.4f} macro_f1={gated_metrics.macro_f1:.4f}"
    )
    for cat in SUPPORTED_CATEGORIES:
        m = gated_metrics.per_category[cat]
        print(
            f"  {cat:<16} P={m.precision:.4f} R={m.recall:.4f} F1={m.f1:.4f} (n={m.support})"
        )

    assert raw_metrics.sample_count == len(eval_set)
    assert raw_metrics.accuracy >= 0.70
    assert raw_metrics.macro_f1 >= 0.70
    assert gated_metrics.accuracy >= 0.70
    assert gated_metrics.macro_f1 >= 0.70
    for cat in SUPPORTED_CATEGORIES:
        assert raw_metrics.per_category[cat].support >= 5


def test_ml_predictions_and_uncertainty_fallback_paths() -> None:
    """Verify clear ML classification, keyword fallback on uncertainty, and General low-confidence fallback."""
    seed = load_seed_dataset()
    clf = TfidfCategoryClassifier().fit(seed, min_samples_per_class=5)

    billing_pred = clf.predict(
        "Need PDF tax invoice copy",
        "Accounting needs the VAT invoice PDF for March corporate credit card billing.",
        min_confidence=0.25,
        min_margin=0.05,
    )
    assert billing_pred.predicted_category == "Billing"
    assert billing_pred.source == SOURCE_ML_MODEL
    assert 0.0 <= billing_pred.confidence <= 1.0
    assert billing_pred.is_low_confidence is False

    # Force high confidence threshold so ML defers to deterministic keyword fallback.
    uncertain_but_keyword_clear = clf.predict(
        "Webhook signature fails behind firewall",
        "TLS handshake and SAML SSO webhook validation fail with HTTP 429 rate limit.",
        min_confidence=0.99,
        min_margin=0.50,
    )
    assert uncertain_but_keyword_clear.predicted_category == "Technical"
    assert uncertain_but_keyword_clear.source == SOURCE_FALLBACK_RULES
    assert uncertain_but_keyword_clear.fallback_reason == "low_confidence_or_margin"
    assert 0.0 <= uncertain_but_keyword_clear.confidence <= 1.0

    # Vague / zero-signal text where both ML and keyword rules are uncertain returns General.
    vague_pred = clf.predict(
        "Quick question please",
        "Hello team, can someone check this when you have a moment today?",
        min_confidence=0.45,
        min_margin=0.10,
    )
    assert vague_pred.predicted_category == "General"
    assert vague_pred.source == SOURCE_FALLBACK_RULES
    assert vague_pred.is_low_confidence is True
    assert vague_pred.confidence <= 0.30

    # Blank / whitespace input safely falls back to General without calling ML.
    empty_pred = clf.predict("   ", "\t\n ")
    assert empty_pred.predicted_category == "General"
    assert empty_pred.source == SOURCE_FALLBACK_RULES
    assert empty_pred.is_low_confidence is True
    assert empty_pred.fallback_reason == "empty_input"


def test_insufficient_training_data_disables_ml_and_uses_safe_fallback() -> None:
    """Insufficient or missing-category datasets must never fit misleading models."""
    incomplete_samples = [
        LabeledTicketSample("Invoice bug", "Charged twice on Visa statement", "Billing"),
        LabeledTicketSample("Refund needed", "Please refund duplicate invoice", "Billing"),
    ]
    with pytest.raises(InsufficientTrainingDataError):
        TfidfCategoryClassifier().fit(incomplete_samples, min_samples_per_class=5)

    # Service initialization catches insufficient data gracefully and degrades to fallback.
    service = CategoryClassificationService(settings=_make_settings())
    ready = service.initialize(samples=incomplete_samples)
    assert ready is False
    assert service.ml_ready is False
    assert service.last_init_error == "insufficient_training_data"

    pred = service.predict_category(
        "MFA locked out",
        "Lost two-factor authenticator phone and locked out of user account.",
    )
    assert pred.predicted_category == "Account"
    assert pred.source == SOURCE_FALLBACK_RULES
    assert pred.fallback_reason == "insufficient_training_data"


def test_unavailable_disabled_or_broken_model_falls_back_gracefully() -> None:
    """Disabled config, uninitialized model, and inference exceptions safely use fallback."""
    disabled_service = CategoryClassificationService(
        settings=_make_settings(AI_CATEGORIZATION_ENABLED=False)
    )
    assert disabled_service.initialize() is False
    assert disabled_service.ml_ready is False
    disabled_pred = disabled_service.predict_category(
        "Button freezes on Safari",
        "Unhandled 500 error and TypeError crash when saving ticket.",
    )
    assert disabled_pred.predicted_category == "Bug"
    assert disabled_pred.source == SOURCE_FALLBACK_RULES
    assert disabled_pred.fallback_reason == "ai_categorization_disabled"

    # Uninitialized service degrades safely.
    uninitialized_service = CategoryClassificationService(settings=_make_settings())
    assert uninitialized_service.ml_ready is False
    uninit_pred = uninitialized_service.predict_category("Hello", "Need general assistance.")
    assert uninit_pred.predicted_category == "General"
    assert uninit_pred.source == SOURCE_FALLBACK_RULES

    # Runtime failure inside ML estimator degrades safely instead of raising.
    broken_service = CategoryClassificationService(settings=_make_settings())
    assert broken_service.initialize() is True

    class _ExplodingPipeline:
        classes_ = SUPPORTED_CATEGORIES

        def predict_proba(self, _texts: list[str]) -> object:
            raise RuntimeError("Simulated inference corruption")

    broken_service._classifier._pipeline = _ExplodingPipeline()  # type: ignore[assignment]
    safe_pred = broken_service.predict_category(
        "Duplicate invoice charge",
        "Please issue a refund for the double billing charge.",
    )
    assert safe_pred.predicted_category == "Billing"
    assert safe_pred.source == SOURCE_FALLBACK_RULES
    assert safe_pred.fallback_reason == "ml_inference_error"

    # Direct keyword classifier smoke check on ambiguous text.
    neutral_rule = classify_with_keyword_rules("Checking in", "Thanks for reading this note.")
    assert neutral_rule.predicted_category == "General"
    assert neutral_rule.is_low_confidence is True


def test_settings_validation_rejects_invalid_ai_thresholds() -> None:
    """AI threshold validators reject booleans, out-of-range floats, and tiny sample minimums."""
    for bad_kwargs in (
        {"AI_CATEGORY_MIN_CONFIDENCE": True},
        {"AI_CATEGORY_MIN_CONFIDENCE": 1.2},
        {"AI_CATEGORY_MIN_MARGIN": -0.1},
        {"AI_CATEGORY_MIN_MARGIN": float("nan")},
        {"AI_CATEGORY_MIN_SAMPLES_PER_CLASS": True},
        {"AI_CATEGORY_MIN_SAMPLES_PER_CLASS": 1},
    ):
        with pytest.raises(ValueError):
            _make_settings(**bad_kwargs)


def test_concurrent_predictions_are_thread_safe_and_consistent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent multi-threaded predictions share the in-memory singleton without races."""
    reset_category_ai_service()
    monkeypatch.setattr("app.ai.service.get_settings", lambda: _make_settings())

    try:
        service = get_category_ai_service()
        assert service.ml_ready is True

        prompts = [
            ("SAML SSO setup issue", "Okta certificate verification failing on webhook endpoint."),
            ("Double charge on invoice", "Credit card billed twice, need refund receipt PDF."),
            ("Locked out of MFA", "Lost authenticator device and need account unlock."),
            ("App crashes with 500 error", "Traceback when downloading attachment in Chrome."),
            ("Add dark mode theme", "Feature request to add dark mode and Slack alerts."),
            ("Support hours question", "What are your operating hours and GDPR policy?"),
        ]
        baseline = [service.predict_category(t, d) for t, d in prompts]

        barrier = threading.Barrier(8, timeout=10)

        def _worker(worker_idx: int) -> list[tuple[str, float, str]]:
            barrier.wait()
            results: list[tuple[str, float, str]] = []
            for offset in range(len(prompts)):
                title, desc = prompts[(worker_idx + offset) % len(prompts)]
                pred = service.predict_category(title, desc)
                results.append((pred.predicted_category, pred.confidence, pred.source))
            return results

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_worker, idx) for idx in range(8)]
            all_outputs = [f.result(timeout=15) for f in futures]

        for worker_idx, worker_results in enumerate(all_outputs):
            for offset, got in enumerate(worker_results):
                expected = baseline[(worker_idx + offset) % len(prompts)]
                assert got == (
                    expected.predicted_category,
                    expected.confidence,
                    expected.source,
                )
    finally:
        reset_category_ai_service()
