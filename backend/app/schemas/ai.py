"""Pydantic v2 schemas for staff-only AI ticket categorization endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.models.enums import (
    AiClassificationSource,
    SentimentLabel,
    TicketCategory,
    TicketPriority,
    TicketStatus,
)
from app.schemas.ticket import StrictVersionInt


class AiCategorizeRequest(BaseModel):
    """Optimistic-concurrency request payload for refreshing AI category suggestion."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt


class AiPriorityRequest(BaseModel):
    """Optimistic-concurrency request payload for refreshing AI priority prediction."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt


class AiCategorySuggestionResponse(BaseModel):
    """Staff-only AI ticket category suggestion alongside human review state."""

    ticket_id: int
    version: int
    current_category: TicketCategory
    predicted_category: TicketCategory | None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    source: AiClassificationSource | None
    is_low_confidence: bool
    persisted: bool
    ai_category_reviewed: bool
    ai_category_overridden: bool


class AiPrioritySuggestionResponse(BaseModel):
    """Staff-only AI ticket priority suggestion alongside human review state."""

    ticket_id: int
    version: int
    current_priority: TicketPriority
    predicted_priority: TicketPriority | None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    source: AiClassificationSource | None
    is_low_confidence: bool
    persisted: bool
    ai_priority_reviewed: bool
    ai_priority_overridden: bool


class AiSentimentRefreshRequest(BaseModel):
    """Optimistic-concurrency request payload for refreshing AI sentiment analysis."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt


class AiSentimentReviewRequest(BaseModel):
    """Optimistic-concurrency payload for confirming or overriding ticket sentiment/urgency."""

    model_config = ConfigDict(extra="forbid")

    version: StrictVersionInt
    sentiment_label: SentimentLabel | None = None
    is_urgent_or_angry: StrictBool | None = None

    @model_validator(mode="after")
    def validate_at_least_one_review_field(self) -> AiSentimentReviewRequest:
        """Require at least sentiment_label or is_urgent_or_angry when submitting a review."""
        if self.sentiment_label is None and self.is_urgent_or_angry is None:
            raise ValueError(
                "At least one of sentiment_label or is_urgent_or_angry must be provided."
            )
        return self


class AiSentimentResponse(BaseModel):
    """Staff-only AI sentiment & urgency analysis result alongside human review state."""

    ticket_id: int
    version: int
    sentiment_label: SentimentLabel | None
    sentiment_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    is_urgent_or_angry: bool
    source: AiClassificationSource | None
    is_low_confidence: bool
    persisted: bool
    analyzed_source: Literal["customer_comment", "ticket_body"]
    analyzed_comment_id: int | None = None
    ai_sentiment_reviewed: bool
    ai_sentiment_overridden: bool


class AiReplySuggestionRequest(BaseModel):
    """Optional read-only draft generation options for POST reply suggestion."""

    model_config = ConfigDict(extra="forbid")

    include_latest_customer_comment: StrictBool = True


class AiSimilarResolutionReference(BaseModel):
    """Grounded same-company historical resolution metadata shown to internal staff."""

    ticket_id: int
    title: str
    status: TicketStatus
    similarity_score: float = Field(ge=0.0, le=1.0)
    resolved_at: datetime | None = None
    resolution_reply_excerpt: str


class AiReplySuggestionResponse(BaseModel):
    """Staff-only editable reply draft suggestion (never auto-sent)."""

    ticket_id: int
    version: int
    draft_body: str
    source: Literal["tfidf_similarity", "fallback_template"]
    is_draft_only: bool = True
    fallback_reason: str | None = None
    analyzed_query_source: Literal["ticket_body", "ticket_body_and_customer_comment"]
    similar_tickets: list[AiSimilarResolutionReference]
