"""User-scoped in-app notification feed, unread count, and read-state API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query, status as http_status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.notification import (
    NotificationMarkAllReadResponse,
    NotificationResponse,
    NotificationUnreadCountResponse,
)
from app.services import notification_service

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get(
    "",
    response_model=PaginatedResponse[NotificationResponse],
    status_code=http_status.HTTP_200_OK,
    summary="List paginated in-app notifications for the authenticated user",
)
def list_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[NotificationResponse]:
    """Return newest-first in-app notifications strictly owned by the caller."""
    return notification_service.list_notifications(
        db,
        acting_user=current_user,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/unread-count",
    response_model=NotificationUnreadCountResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Get unread in-app notification count for the authenticated user",
)
def get_unread_notification_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationUnreadCountResponse:
    """Return the exact unread notification count for the authenticated caller."""
    return notification_service.get_unread_count(db, acting_user=current_user)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Mark one owned in-app notification as read",
)
def mark_notification_read(
    notification_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    """Mark a single owned notification read idempotently."""
    return notification_service.mark_notification_read(
        db,
        notification_id,
        acting_user=current_user,
    )


@router.post(
    "/read-all",
    response_model=NotificationMarkAllReadResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Mark all unread in-app notifications for the authenticated user as read",
)
def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationMarkAllReadResponse:
    """Mark all unread notifications owned by the caller as read."""
    return notification_service.mark_all_notifications_read(
        db,
        acting_user=current_user,
    )
