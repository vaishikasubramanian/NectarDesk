"""Staff-only AI ticket categorization API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Path, status as http_status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_staff
from app.models.user import User
from app.schemas.ai import (
    AiCategorizeRequest,
    AiCategorySuggestionResponse,
    AiPriorityRequest,
    AiPrioritySuggestionResponse,
    AiReplySuggestionRequest,
    AiReplySuggestionResponse,
    AiSentimentRefreshRequest,
    AiSentimentResponse,
    AiSentimentReviewRequest,
)
from app.services import ticket_service

router = APIRouter(prefix="/ai", tags=["AI"])


@router.get(
    "/tickets/{ticket_id}/categorize",
    response_model=AiCategorySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Get AI category suggestion for a ticket (internal staff only)",
)
def get_ticket_ai_category(
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiCategorySuggestionResponse:
    """Return persisted AI category suggestion or read-only live fallback without mutating DB."""
    return ticket_service.get_ticket_ai_category_suggestion(
        db,
        ticket_id,
        acting_user=current_user,
    )


@router.post(
    "/tickets/{ticket_id}/categorize",
    response_model=AiCategorySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Refresh persisted AI category suggestion with optimistic locking",
)
def refresh_ticket_ai_category(
    payload: AiCategorizeRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiCategorySuggestionResponse:
    """Re-run AI categorization on a ticket without altering ticket category or review state."""
    return ticket_service.refresh_ticket_ai_category(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.get(
    "/tickets/{ticket_id}/priority",
    response_model=AiPrioritySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Get AI priority suggestion for a ticket (internal staff only)",
)
def get_ticket_ai_priority(
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiPrioritySuggestionResponse:
    """Return persisted AI priority suggestion or read-only live fallback without mutating DB."""
    return ticket_service.get_ticket_ai_priority_suggestion(
        db,
        ticket_id,
        acting_user=current_user,
    )


@router.post(
    "/tickets/{ticket_id}/priority",
    response_model=AiPrioritySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Refresh persisted AI priority suggestion with optimistic locking",
)
def refresh_ticket_ai_priority(
    payload: AiPriorityRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiPrioritySuggestionResponse:
    """Re-run AI priority prediction without altering ticket priority, SLA, or review status."""
    return ticket_service.refresh_ticket_ai_priority(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.get(
    "/tickets/{ticket_id}/sentiment",
    response_model=AiSentimentResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Get AI sentiment & urgency analysis for a ticket (internal staff only)",
)
def get_ticket_ai_sentiment(
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiSentimentResponse:
    """Return stored sentiment & urgency or read-only live fallback without mutating DB."""
    return ticket_service.get_ticket_ai_sentiment(
        db,
        ticket_id,
        acting_user=current_user,
    )


@router.post(
    "/tickets/{ticket_id}/sentiment",
    response_model=AiSentimentResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Refresh unreviewed AI sentiment & urgency analysis with optimistic locking",
)
def refresh_ticket_ai_sentiment(
    payload: AiSentimentRefreshRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiSentimentResponse:
    """Re-run sentiment & urgency analysis unless already staff-reviewed."""
    return ticket_service.refresh_ticket_ai_sentiment(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.patch(
    "/tickets/{ticket_id}/sentiment-review",
    response_model=AiSentimentResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Confirm or override ticket sentiment & urgency (internal staff only)",
)
def review_ticket_ai_sentiment(
    payload: AiSentimentReviewRequest,
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiSentimentResponse:
    """Confirm or override AI sentiment & urgency flags with optimistic locking."""
    return ticket_service.review_ticket_ai_sentiment(
        db,
        ticket_id,
        payload,
        acting_user=current_user,
    )


@router.get(
    "/tickets/{ticket_id}/reply-suggestion",
    response_model=AiReplySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Generate draft AI reply suggestion from same-company resolved tickets (internal staff only)",
)
def get_ticket_ai_reply_suggestion(
    ticket_id: int = Path(..., ge=1),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiReplySuggestionResponse:
    """Return a non-persisted editable draft reply grounded in same-company resolved history."""
    return ticket_service.get_ticket_ai_reply_suggestion(
        db,
        ticket_id,
        acting_user=current_user,
    )


@router.post(
    "/tickets/{ticket_id}/reply-suggestion",
    response_model=AiReplySuggestionResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Regenerate draft AI reply suggestion without modifying or sending (internal staff only)",
)
def regenerate_ticket_ai_reply_suggestion(
    ticket_id: int = Path(..., ge=1),
    payload: AiReplySuggestionRequest | None = Body(default=None),
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> AiReplySuggestionResponse:
    """Regenerate a non-persisted draft reply suggestion without auto-sending or mutating ticket state."""
    include_customer_comment = (
        payload.include_latest_customer_comment if payload is not None else True
    )
    return ticket_service.get_ticket_ai_reply_suggestion(
        db,
        ticket_id,
        acting_user=current_user,
        include_latest_customer_comment=include_customer_comment,
    )
