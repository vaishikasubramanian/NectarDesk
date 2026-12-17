"""Thread-safe in-memory AI service coordinating category prediction and fallback."""

from __future__ import annotations

from collections.abc import Sequence
import logging
import threading

from app.ai.category_classifier import (
    CategoryPrediction,
    InsufficientTrainingDataError,
    TextTicketSample,
    TfidfCategoryClassifier,
    classify_with_keyword_rules,
)
from app.ai.datasets import (
    load_priority_seed_dataset,
    load_seed_dataset,
    load_sentiment_seed_dataset,
)
from app.ai.priority_classifier import (
    PriorityPrediction,
    TextPrioritySample,
    TfidfPriorityClassifier,
    classify_priority_with_keyword_rules,
)
from app.ai.reply_suggester import (
    HistoricalResolutionCandidate,
    ReplyDraftSuggestion,
    TfidfReplySuggester,
    generate_fallback_reply_draft,
)
from app.ai.sentiment_analyzer import (
    SentimentPrediction,
    TextSentimentSample,
    TfidfSentimentAnalyzer,
    classify_sentiment_with_rules,
)
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class CategoryClassificationService:
    """Thread-safe in-memory facade for local ticket category classification.

    Trains exclusively from the bundled curated seed dataset in Stage AI-1.1 with
    zero database access and deterministic fallback when disabled, untrained, or failing.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._lock = threading.RLock()
        self._settings = settings
        self._classifier = TfidfCategoryClassifier()
        self._ml_ready = False
        self._last_init_error: str | None = None

    def _active_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

    @property
    def ml_ready(self) -> bool:
        """Return whether an in-memory ML model is trained and available."""
        with self._lock:
            return self._ml_ready and self._classifier.is_fitted

    @property
    def last_init_error(self) -> str | None:
        """Return reason code/summary if ML initialization was skipped or failed."""
        with self._lock:
            return self._last_init_error

    def initialize(
        self,
        samples: Sequence[TextTicketSample] | None = None,
    ) -> bool:
        """Train the in-memory classifier from curated seed samples; return ML readiness."""
        settings = self._active_settings()
        if not settings.AI_CATEGORIZATION_ENABLED:
            with self._lock:
                self._classifier = TfidfCategoryClassifier()
                self._ml_ready = False
                self._last_init_error = "ai_categorization_disabled"
            logger.info("AI categorization disabled by configuration; using rule fallback only.")
            return False

        try:
            training_samples = load_seed_dataset() if samples is None else tuple(samples)
            new_classifier = TfidfCategoryClassifier().fit(
                training_samples,
                min_samples_per_class=settings.AI_CATEGORY_MIN_SAMPLES_PER_CLASS,
            )
        except InsufficientTrainingDataError as exc:
            with self._lock:
                self._classifier = TfidfCategoryClassifier()
                self._ml_ready = False
                self._last_init_error = "insufficient_training_data"
            logger.warning("AI category training skipped (%s); using fallback rules.", exc)
            return False
        except Exception as exc:
            with self._lock:
                self._classifier = TfidfCategoryClassifier()
                self._ml_ready = False
                self._last_init_error = f"training_failed:{type(exc).__name__}"
            logger.warning(
                "AI category training failed safely (%s); using fallback rules.",
                type(exc).__name__,
            )
            return False

        with self._lock:
            self._classifier = new_classifier
            self._ml_ready = True
            self._last_init_error = None
        logger.info(
            "AI category classifier initialized in memory with %d curated seed samples.",
            len(training_samples),
        )
        return True

    def mark_unavailable(self, reason: str = "model_unavailable") -> None:
        """Clear the active ML classifier so all requests use deterministic fallback."""
        with self._lock:
            self._classifier = TfidfCategoryClassifier()
            self._ml_ready = False
            self._last_init_error = reason

    def predict_category(
        self,
        title: str,
        description: str,
    ) -> CategoryPrediction:
        """Predict ticket category safely using ML if available/certain, else fallback."""
        settings = self._active_settings()
        if not settings.AI_CATEGORIZATION_ENABLED:
            return classify_with_keyword_rules(
                title,
                description,
                fallback_reason="ai_categorization_disabled",
            )

        with self._lock:
            classifier = self._classifier
            ready = self._ml_ready and classifier.is_fitted
            init_reason = self._last_init_error or "model_unavailable"

        if not ready:
            return classify_with_keyword_rules(
                title,
                description,
                fallback_reason=init_reason,
            )

        try:
            return classifier.predict(
                title,
                description,
                min_confidence=settings.AI_CATEGORY_MIN_CONFIDENCE,
                min_margin=settings.AI_CATEGORY_MIN_MARGIN,
            )
        except Exception as exc:
            logger.warning(
                "AI category service fell back after unexpected prediction error (%s).",
                type(exc).__name__,
            )
            return classify_with_keyword_rules(
                title,
                description,
                fallback_reason="service_prediction_error",
            )


_service_lock = threading.RLock()
_singleton_service: CategoryClassificationService | None = None


def get_category_ai_service() -> CategoryClassificationService:
    """Return the process-wide in-memory CategoryClassificationService singleton."""
    global _singleton_service
    with _service_lock:
        if _singleton_service is None:
            service = CategoryClassificationService()
            service.initialize()
            _singleton_service = service
        return _singleton_service


def reset_category_ai_service() -> None:
    """Clear the singleton service instance (used in automated unit tests)."""
    global _singleton_service
    with _service_lock:
        _singleton_service = None


class PriorityClassificationService:
    """Thread-safe in-memory facade for local ticket priority prediction.

    Operates independently from CategoryClassificationService with its own model,
    threshold settings, seed corpus, and deterministic keyword/Medium fallback.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._lock = threading.RLock()
        self._settings = settings
        self._classifier = TfidfPriorityClassifier()
        self._ml_ready = False
        self._last_init_error: str | None = None

    def _active_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

    @property
    def ml_ready(self) -> bool:
        """Return whether an in-memory priority ML model is trained and available."""
        with self._lock:
            return self._ml_ready and self._classifier.is_fitted

    @property
    def last_init_error(self) -> str | None:
        """Return reason code/summary if priority ML initialization was skipped or failed."""
        with self._lock:
            return self._last_init_error

    def initialize(
        self,
        samples: Sequence[TextPrioritySample] | None = None,
    ) -> bool:
        """Train the in-memory priority classifier from curated seed samples."""
        settings = self._active_settings()
        if not settings.AI_PRIORITY_ENABLED:
            with self._lock:
                self._classifier = TfidfPriorityClassifier()
                self._ml_ready = False
                self._last_init_error = "ai_priority_disabled"
            logger.info("AI priority prediction disabled by configuration; using rule fallback only.")
            return False

        try:
            training_samples = (
                load_priority_seed_dataset() if samples is None else tuple(samples)
            )
            new_classifier = TfidfPriorityClassifier().fit(
                training_samples,
                min_samples_per_class=settings.AI_PRIORITY_MIN_SAMPLES_PER_CLASS,
            )
        except InsufficientTrainingDataError as exc:
            with self._lock:
                self._classifier = TfidfPriorityClassifier()
                self._ml_ready = False
                self._last_init_error = "insufficient_training_data"
            logger.warning("AI priority training skipped (%s); using fallback rules.", exc)
            return False
        except Exception as exc:
            with self._lock:
                self._classifier = TfidfPriorityClassifier()
                self._ml_ready = False
                self._last_init_error = f"training_failed:{type(exc).__name__}"
            logger.warning(
                "AI priority training failed safely (%s); using fallback rules.",
                type(exc).__name__,
            )
            return False

        with self._lock:
            self._classifier = new_classifier
            self._ml_ready = True
            self._last_init_error = None
        logger.info(
            "AI priority classifier initialized in memory with %d curated seed samples.",
            len(training_samples),
        )
        return True

    def mark_unavailable(self, reason: str = "model_unavailable") -> None:
        """Clear the active priority ML classifier so predictions use fallback rules."""
        with self._lock:
            self._classifier = TfidfPriorityClassifier()
            self._ml_ready = False
            self._last_init_error = reason

    def predict_priority(
        self,
        title: str,
        description: str,
    ) -> PriorityPrediction:
        """Predict ticket priority safely using ML if certain, else keyword/Medium fallback."""
        settings = self._active_settings()
        if not settings.AI_PRIORITY_ENABLED:
            return classify_priority_with_keyword_rules(
                title,
                description,
                fallback_reason="ai_priority_disabled",
            )

        with self._lock:
            classifier = self._classifier
            ready = self._ml_ready and classifier.is_fitted
            init_reason = self._last_init_error or "model_unavailable"

        if not ready:
            return classify_priority_with_keyword_rules(
                title,
                description,
                fallback_reason=init_reason,
            )

        try:
            return classifier.predict(
                title,
                description,
                min_confidence=settings.AI_PRIORITY_MIN_CONFIDENCE,
                min_margin=settings.AI_PRIORITY_MIN_MARGIN,
            )
        except Exception as exc:
            logger.warning(
                "AI priority service fell back after unexpected prediction error (%s).",
                type(exc).__name__,
            )
            return classify_priority_with_keyword_rules(
                title,
                description,
                fallback_reason="service_prediction_error",
            )


_priority_service_lock = threading.RLock()
_priority_singleton_service: PriorityClassificationService | None = None


def get_priority_ai_service() -> PriorityClassificationService:
    """Return the process-wide in-memory PriorityClassificationService singleton."""
    global _priority_singleton_service
    with _priority_service_lock:
        if _priority_singleton_service is None:
            service = PriorityClassificationService()
            service.initialize()
            _priority_singleton_service = service
        return _priority_singleton_service


def reset_priority_ai_service() -> None:
    """Clear the priority singleton service instance (used in automated unit tests)."""
    global _priority_singleton_service
    with _priority_service_lock:
        _priority_singleton_service = None


class SentimentAnalysisService:
    """Thread-safe in-memory facade for local ticket sentiment & urgency analysis.

    Operates independently from category and priority classifiers with its own
    in-memory TF-IDF + LogisticRegression model and negation-aware lexicon fallback.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self._lock = threading.RLock()
        self._settings = settings
        self._analyzer = TfidfSentimentAnalyzer()
        self._ml_ready = False
        self._last_init_error: str | None = None

    def _active_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

    @property
    def ml_ready(self) -> bool:
        """Return whether an in-memory sentiment ML model is trained and available."""
        with self._lock:
            return self._ml_ready and self._analyzer.is_fitted

    @property
    def last_init_error(self) -> str | None:
        """Return reason code/summary if sentiment ML initialization was skipped or failed."""
        with self._lock:
            return self._last_init_error

    def initialize(
        self,
        samples: Sequence[TextSentimentSample] | None = None,
    ) -> bool:
        """Train the in-memory sentiment analyzer from curated seed samples."""
        settings = self._active_settings()
        if not settings.AI_SENTIMENT_ENABLED:
            with self._lock:
                self._analyzer = TfidfSentimentAnalyzer()
                self._ml_ready = False
                self._last_init_error = "ai_sentiment_disabled"
            logger.info("AI sentiment analysis disabled by configuration; using rule fallback only.")
            return False

        try:
            training_samples = (
                load_sentiment_seed_dataset() if samples is None else tuple(samples)
            )
            new_analyzer = TfidfSentimentAnalyzer().fit(
                training_samples,
                min_samples_per_class=settings.AI_SENTIMENT_MIN_SAMPLES_PER_CLASS,
            )
        except InsufficientTrainingDataError as exc:
            with self._lock:
                self._analyzer = TfidfSentimentAnalyzer()
                self._ml_ready = False
                self._last_init_error = "insufficient_training_data"
            logger.warning("AI sentiment training skipped (%s); using fallback rules.", exc)
            return False
        except Exception as exc:
            with self._lock:
                self._analyzer = TfidfSentimentAnalyzer()
                self._ml_ready = False
                self._last_init_error = f"training_failed:{type(exc).__name__}"
            logger.warning(
                "AI sentiment training failed safely (%s); using fallback rules.",
                type(exc).__name__,
            )
            return False

        with self._lock:
            self._analyzer = new_analyzer
            self._ml_ready = True
            self._last_init_error = None
        logger.info(
            "AI sentiment analyzer initialized in memory with %d curated seed samples.",
            len(training_samples),
        )
        return True

    def mark_unavailable(self, reason: str = "model_unavailable") -> None:
        """Clear the active sentiment ML analyzer so predictions use fallback rules."""
        with self._lock:
            self._analyzer = TfidfSentimentAnalyzer()
            self._ml_ready = False
            self._last_init_error = reason

    def analyze_text(self, text: str) -> SentimentPrediction:
        """Analyze sentiment & urgency safely using ML when certain, else lexicon fallback."""
        settings = self._active_settings()
        if not settings.AI_SENTIMENT_ENABLED:
            return classify_sentiment_with_rules(
                text,
                fallback_reason="ai_sentiment_disabled",
            )

        with self._lock:
            analyzer = self._analyzer
            ready = self._ml_ready and analyzer.is_fitted
            init_reason = self._last_init_error or "model_unavailable"

        if not ready:
            return classify_sentiment_with_rules(
                text,
                fallback_reason=init_reason,
            )

        try:
            return analyzer.predict(
                text,
                min_confidence=settings.AI_SENTIMENT_MIN_CONFIDENCE,
                min_margin=settings.AI_SENTIMENT_MIN_MARGIN,
            )
        except Exception as exc:
            logger.warning(
                "AI sentiment service fell back after unexpected prediction error (%s).",
                type(exc).__name__,
            )
            return classify_sentiment_with_rules(
                text,
                fallback_reason="service_prediction_error",
            )


_sentiment_service_lock = threading.RLock()
_sentiment_singleton_service: SentimentAnalysisService | None = None


def get_sentiment_ai_service() -> SentimentAnalysisService:
    """Return the process-wide in-memory SentimentAnalysisService singleton."""
    global _sentiment_singleton_service
    with _sentiment_service_lock:
        if _sentiment_singleton_service is None:
            service = SentimentAnalysisService()
            service.initialize()
            _sentiment_singleton_service = service
        return _sentiment_singleton_service


def reset_sentiment_ai_service() -> None:
    """Clear the sentiment singleton service instance (used in automated unit tests)."""
    global _sentiment_singleton_service
    with _sentiment_service_lock:
        _sentiment_singleton_service = None


class ReplySuggestionService:
    """Thread-safe local facade generating editable reply drafts from resolved company tickets."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._lock = threading.RLock()
        self._settings = settings
        self._suggester = TfidfReplySuggester()

    def _active_settings(self) -> Settings:
        return self._settings if self._settings is not None else get_settings()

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
    ) -> ReplyDraftSuggestion:
        """Generate a safe, non-persisted reply draft via TF-IDF similarity or fallback template."""
        settings = self._active_settings()
        analyzed_query_source = (
            "ticket_body_and_customer_comment"
            if (latest_customer_comment or "").strip()
            else "ticket_body"
        )
        if not settings.AI_REPLY_SUGGESTIONS_ENABLED:
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="ai_reply_disabled",
            )

        with self._lock:
            suggester = self._suggester

        try:
            return suggester.suggest_reply(
                title=title,
                description=description,
                category=category,
                candidates=candidates,
                latest_customer_comment=latest_customer_comment,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                min_similarity=settings.AI_REPLY_MIN_SIMILARITY,
                top_k=settings.AI_REPLY_TOP_K,
            )
        except Exception as exc:
            logger.warning(
                "AI reply suggestion service fell back after unexpected error (%s).",
                type(exc).__name__,
            )
            return generate_fallback_reply_draft(
                title=title,
                category=category,
                recipient_name=recipient_name,
                sentiment_label=sentiment_label,
                is_urgent_or_angry=is_urgent_or_angry,
                analyzed_query_source=analyzed_query_source,
                fallback_reason="service_suggestion_error",
            )


_reply_service_lock = threading.RLock()
_reply_singleton_service: ReplySuggestionService | None = None


def get_reply_ai_service() -> ReplySuggestionService:
    """Return the process-wide ReplySuggestionService singleton."""
    global _reply_singleton_service
    with _reply_service_lock:
        if _reply_singleton_service is None:
            _reply_singleton_service = ReplySuggestionService()
        return _reply_singleton_service


def reset_reply_ai_service() -> None:
    """Clear the reply singleton service instance (used in automated unit tests)."""
    global _reply_singleton_service
    with _reply_service_lock:
        _reply_singleton_service = None
