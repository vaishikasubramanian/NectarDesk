"""Unit and held-out evaluation tests for Stage AI-2.2 ticket priority prediction."""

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
    InsufficientTrainingDataError,
)
from app.ai.datasets import (
    LabeledPrioritySample,
    load_priority_eval_dataset,
    load_priority_seed_dataset,
    normalize_sample_text,
    token_jaccard_similarity,
)
from app.ai.priority_classifier import (
    SUPPORTED_PRIORITIES,
    TfidfPriorityClassifier,
    classify_priority_with_keyword_rules,
    validate_priority_training_samples,
)
from app.ai.service import (
    PriorityClassificationService,
    get_priority_ai_service,
    reset_priority_ai_service,
)
from app.core.config import Settings

TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@localhost:5432/nectardesk_test_db"


def _make_settings(**overrides: object) -> Settings:
    """Create isolated Settings without touching .env or database connections."""
    defaults: dict[str, object] = {
        "_env_file": None,
        "DATABASE_URL": TEST_DUMMY_DB_URL,
        "TEST_DATABASE_URL": TEST_DUMMY_DB_URL,
        "AI_PRIORITY_ENABLED": True,
        "AI_PRIORITY_MIN_CONFIDENCE": 0.40,
        "AI_PRIORITY_MIN_MARGIN": 0.08,
        "AI_PRIORITY_MIN_SAMPLES_PER_CLASS": 5,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_priority_classifier_has_no_web_or_database_imports() -> None:
    """Verify priority_classifier.py stays independent of FastAPI, SQLAlchemy, and models."""
    classifier_path = (
        Path(__file__).resolve().parents[1] / "app" / "ai" / "priority_classifier.py"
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


def test_priority_seed_and_held_out_datasets_are_balanced_and_non_overlapping() -> None:
    """Validate 4-class priority balance, coverage, and zero exact/near-duplicate leakage."""
    seed = load_priority_seed_dataset()
    eval_set = load_priority_eval_dataset()

    seed_counts = validate_priority_training_samples(seed, min_samples_per_class=10)
    eval_counts = validate_priority_training_samples(eval_set, min_samples_per_class=5)
    assert set(seed_counts.keys()) == set(SUPPORTED_PRIORITIES)
    assert set(eval_counts.keys()) == set(SUPPORTED_PRIORITIES)
    assert len(set(seed_counts.values())) == 1
    assert len(set(eval_counts.values())) == 1

    seed_norm = [normalize_sample_text(s.title, s.description) for s in seed]
    eval_norm = [normalize_sample_text(s.title, s.description) for s in eval_set]
    assert len(set(seed_norm)) == len(seed_norm)
    assert len(set(eval_norm)) == len(eval_norm)
    assert set(seed_norm).isdisjoint(set(eval_norm))

    for train_item in seed:
        for eval_item in eval_set:
            similarity = token_jaccard_similarity(train_item, eval_item)
            assert similarity < 0.45, (
                f"Near-duplicate leak (jaccard={similarity:.3f}): "
                f"{train_item.title!r} vs {eval_item.title!r}"
            )


def test_priority_model_training_and_held_out_evaluation_with_confusion_matrix() -> None:
    """Train exclusively on priority seed and print accuracy, macro F1, metrics, and 4x4 matrix."""
    seed = load_priority_seed_dataset()
    eval_set = load_priority_eval_dataset()

    clf = TfidfPriorityClassifier().fit(seed, min_samples_per_class=5)
    assert clf.is_fitted is True
    assert clf.class_counts == dict(Counter(s.priority for s in seed))

    raw_metrics = clf.evaluate_raw_ml(eval_set)
    gated_metrics = clf.evaluate_with_fallback(
        eval_set,
        min_confidence=0.40,
        min_margin=0.08,
    )

    print(
        f"\n[Stage AI-2.2 Priority Raw ML] train_n={len(seed)} eval_n={raw_metrics.sample_count} "
        f"accuracy={raw_metrics.accuracy:.4f} macro_f1={raw_metrics.macro_f1:.4f}"
    )
    for prio in SUPPORTED_PRIORITIES:
        m = raw_metrics.per_priority[prio]
        print(
            f"  {prio:<8} P={m.precision:.4f} R={m.recall:.4f} F1={m.f1:.4f} (n={m.support})"
        )
    print(f"  Raw Confusion Matrix (rows/cols={list(raw_metrics.labels)}): {raw_metrics.confusion_matrix}")

    print(
        f"[Stage AI-2.2 Priority ML+Fallback] eval_n={gated_metrics.sample_count} "
        f"accuracy={gated_metrics.accuracy:.4f} macro_f1={gated_metrics.macro_f1:.4f}"
    )
    for prio in SUPPORTED_PRIORITIES:
        m = gated_metrics.per_priority[prio]
        print(
            f"  {prio:<8} P={m.precision:.4f} R={m.recall:.4f} F1={m.f1:.4f} (n={m.support})"
        )
    print(f"  Gated Confusion Matrix (rows/cols={list(gated_metrics.labels)}): {gated_metrics.confusion_matrix}")

    assert raw_metrics.sample_count == len(eval_set)
    assert len(raw_metrics.confusion_matrix) == 4
    assert all(len(row) == 4 for row in raw_metrics.confusion_matrix)
    assert sum(sum(row) for row in raw_metrics.confusion_matrix) == len(eval_set)
    assert raw_metrics.accuracy >= 0.70
    assert raw_metrics.macro_f1 >= 0.70
    assert gated_metrics.accuracy >= 0.70
    assert gated_metrics.macro_f1 >= 0.70


def test_priority_ml_predictions_and_conservative_medium_fallback_paths() -> None:
    """Verify confident ML, keyword fallback on uncertainty, and conservative Medium default."""
    seed = load_priority_seed_dataset()
    clf = TfidfPriorityClassifier().fit(seed, min_samples_per_class=5)

    urgent_pred = clf.predict(
        "Complete production outage across all regions",
        "All customer portals return 503 Service Unavailable and everyone is locked out right now.",
        min_confidence=0.25,
        min_margin=0.05,
    )
    assert urgent_pred.predicted_priority == "Urgent"
    assert urgent_pred.source == SOURCE_ML_MODEL
    assert 0.0 <= urgent_pred.confidence <= 1.0
    assert urgent_pred.is_low_confidence is False

    # Force uncertainty threshold so ML routes to deterministic keyword fallback.
    keyword_fallback = clf.predict(
        "Cosmetic typo with zero functional impact",
        "No rush, noticed a small visual typo in tooltip text.",
        min_confidence=0.99,
        min_margin=0.50,
    )
    assert keyword_fallback.predicted_priority == "Low"
    assert keyword_fallback.source == SOURCE_FALLBACK_RULES
    assert keyword_fallback.fallback_reason == "low_confidence_or_margin"

    # Vague zero-signal text falls back conservatively to Medium with low confidence.
    vague_pred = clf.predict(
        "Quick question please",
        "Hello team, can someone check this item when you get a chance today?",
        min_confidence=0.45,
        min_margin=0.10,
    )
    assert vague_pred.predicted_priority == "Medium"
    assert vague_pred.source == SOURCE_FALLBACK_RULES
    assert vague_pred.is_low_confidence is True
    assert vague_pred.confidence <= 0.30

    empty_pred = clf.predict("   ", "\t\n ")
    assert empty_pred.predicted_priority == "Medium"
    assert empty_pred.source == SOURCE_FALLBACK_RULES
    assert empty_pred.is_low_confidence is True
    assert empty_pred.fallback_reason == "empty_input"


def test_insufficient_priority_training_data_disables_ml_and_uses_safe_fallback() -> None:
    """Missing classes or sparse samples must disable ML and use deterministic fallback."""
    incomplete = [
        LabeledPrioritySample("Site down", "All users locked out globally with 503.", "Urgent"),
        LabeledPrioritySample("Minor typo", "Cosmetic visual typo, no rush.", "Low"),
    ]
    with pytest.raises(InsufficientTrainingDataError):
        TfidfPriorityClassifier().fit(incomplete, min_samples_per_class=5)

    service = PriorityClassificationService(settings=_make_settings())
    assert service.initialize(samples=incomplete) is False
    assert service.ml_ready is False
    assert service.last_init_error == "insufficient_training_data"

    pred = service.predict_priority(
        "Complete outage",
        "503 Service Unavailable across all regions right now.",
    )
    assert pred.predicted_priority == "Urgent"
    assert pred.source == SOURCE_FALLBACK_RULES
    assert pred.fallback_reason == "insufficient_training_data"


def test_unavailable_disabled_or_broken_priority_model_falls_back_gracefully() -> None:
    """Disabled config, uninitialized service, and estimator errors safely degrade to fallback."""
    disabled_service = PriorityClassificationService(
        settings=_make_settings(AI_PRIORITY_ENABLED=False)
    )
    assert disabled_service.initialize() is False
    disabled_pred = disabled_service.predict_priority(
        "Critical security breach",
        "Unauthorized account takeover with credential leak detected.",
    )
    assert disabled_pred.predicted_priority == "Urgent"
    assert disabled_pred.source == SOURCE_FALLBACK_RULES
    assert disabled_pred.fallback_reason == "ai_priority_disabled"

    uninit_service = PriorityClassificationService(settings=_make_settings())
    assert uninit_service.ml_ready is False
    uninit_pred = uninit_service.predict_priority("Hello", "Checking in briefly.")
    assert uninit_pred.predicted_priority == "Medium"
    assert uninit_pred.source == SOURCE_FALLBACK_RULES

    broken_service = PriorityClassificationService(settings=_make_settings())
    assert broken_service.initialize() is True

    class _ExplodingPipeline:
        classes_ = SUPPORTED_PRIORITIES

        def predict_proba(self, _texts: list[str]) -> object:
            raise RuntimeError("Simulated priority model corruption")

    broken_service._classifier._pipeline = _ExplodingPipeline()  # type: ignore[assignment]
    safe_pred = broken_service.predict_priority(
        "Overdue invoice risk of suspension tomorrow",
        "Card payment failing with deadline tomorrow.",
    )
    assert safe_pred.predicted_priority == "High"
    assert safe_pred.source == SOURCE_FALLBACK_RULES
    assert safe_pred.fallback_reason == "ml_inference_error"

    ambiguous = classify_priority_with_keyword_rules("Note", "Thank you for your help.")
    assert ambiguous.predicted_priority == "Medium"
    assert ambiguous.is_low_confidence is True


def test_settings_validation_rejects_invalid_priority_thresholds() -> None:
    """AI priority threshold validators reject booleans, NaN, out-of-range, and <2 samples."""
    for bad_kwargs in (
        {"AI_PRIORITY_MIN_CONFIDENCE": True},
        {"AI_PRIORITY_MIN_CONFIDENCE": 1.5},
        {"AI_PRIORITY_MIN_MARGIN": -0.2},
        {"AI_PRIORITY_MIN_MARGIN": float("nan")},
        {"AI_PRIORITY_MIN_SAMPLES_PER_CLASS": False},
        {"AI_PRIORITY_MIN_SAMPLES_PER_CLASS": 1},
    ):
        with pytest.raises(ValueError):
            _make_settings(**bad_kwargs)


def test_concurrent_priority_predictions_are_thread_safe_and_consistent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent multi-threaded priority predictions share the singleton safely."""
    reset_priority_ai_service()
    monkeypatch.setattr("app.ai.service.get_settings", lambda: _make_settings())

    try:
        service = get_priority_ai_service()
        assert service.ml_ready is True

        prompts = [
            ("Complete production outage", "All portals return 503 Service Unavailable right now."),
            ("Failed invoice charge risks suspension", "Credit card retry failing before tomorrow's deadline."),
            ("Update billing email for next cycle", "Please change AP mailbox for next month's PDF statements."),
            ("Dark mode suggestion", "Nice-to-have wish-list UI enhancement with no rush."),
        ]
        baseline = [service.predict_priority(t, d) for t, d in prompts]
        barrier = threading.Barrier(8, timeout=10)

        def _worker(worker_idx: int) -> list[tuple[str, float, str]]:
            barrier.wait()
            out: list[tuple[str, float, str]] = []
            for offset in range(len(prompts)):
                title, desc = prompts[(worker_idx + offset) % len(prompts)]
                pred = service.predict_priority(title, desc)
                out.append((pred.predicted_priority, pred.confidence, pred.source))
            return out

        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_worker, idx) for idx in range(8)]
            results = [f.result(timeout=15) for f in futures]

        for worker_idx, worker_res in enumerate(results):
            for offset, got in enumerate(worker_res):
                expected = baseline[(worker_idx + offset) % len(prompts)]
                assert got == (
                    expected.predicted_priority,
                    expected.confidence,
                    expected.source,
                )
    finally:
        reset_priority_ai_service()
