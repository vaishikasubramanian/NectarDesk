"""Role-scoped analytics dashboard endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status as http_status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.schemas.dashboard import DashboardResponse
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get(
    "",
    response_model=DashboardResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Retrieve role-scoped dashboard analytics",
)
def get_role_dashboard(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DashboardResponse:
    """Return company-, agent-, team-, or system-scoped metrics for the caller's role."""
    return dashboard_service.get_dashboard(db, acting_user=current_user)
