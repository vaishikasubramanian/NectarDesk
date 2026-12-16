"""Priority-based SLA policy read (internal staff) and configuration (Admin-only) routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, status as http_status
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin, require_staff
from app.models.enums import TicketPriority
from app.models.user import User
from app.schemas.sla import SlaPolicyResponse, SlaPolicyUpdateRequest
from app.services import sla_service

router = APIRouter(prefix="/sla-policies", tags=["SLA Policies"])


@router.get(
    "",
    response_model=list[SlaPolicyResponse],
    status_code=http_status.HTTP_200_OK,
    summary="List priority-based SLA policies (internal staff only)",
)
def list_sla_policies(
    current_user: User = Depends(require_staff),
    db: Session = Depends(get_db),
) -> list[SlaPolicyResponse]:
    """Return configured SLA first-response and resolution targets for all priorities."""
    return sla_service.list_sla_policies(db, acting_user=current_user)


@router.patch(
    "/{priority}",
    response_model=SlaPolicyResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Update SLA target minutes for a ticket priority (Admin only)",
)
def update_sla_policy(
    payload: SlaPolicyUpdateRequest,
    priority: TicketPriority = Path(...),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SlaPolicyResponse:
    """Update SLA targets for a priority without altering existing ticket snapshots."""
    return sla_service.update_sla_policy(
        db,
        priority,
        payload,
        acting_user=current_user,
    )
