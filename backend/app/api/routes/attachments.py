"""Ticket and attachment upload, listing, and authorized download API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile, status as http_status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.models.user import User
from app.schemas.attachment import AttachmentResponse
from app.schemas.common import PaginatedResponse
from app.services import attachment_service

router = APIRouter(tags=["Attachments"])


@router.post(
    "/tickets/{ticket_id}/attachments",
    response_model=AttachmentResponse,
    status_code=http_status.HTTP_201_CREATED,
    summary="Upload a validated file attachment to an accessible ticket",
)
def upload_ticket_attachment(
    ticket_id: int = Path(..., ge=1),
    file: UploadFile = File(...),
    comment_id: int | None = Form(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AttachmentResponse:
    """Validate access, lifecycle state, and file content, then store the attachment."""
    return attachment_service.upload_attachment(
        db,
        ticket_id,
        file,
        acting_user=current_user,
        comment_id=comment_id,
    )


@router.get(
    "/tickets/{ticket_id}/attachments",
    response_model=PaginatedResponse[AttachmentResponse],
    status_code=http_status.HTTP_200_OK,
    summary="List paginated attachments for an accessible ticket",
)
def list_ticket_attachments(
    ticket_id: int = Path(..., ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AttachmentResponse]:
    """Return paginated attachment metadata, hiding internal-note files from Customers."""
    return attachment_service.list_attachments(
        db,
        ticket_id,
        acting_user=current_user,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/attachments/{attachment_id}/download",
    response_class=FileResponse,
    status_code=http_status.HTTP_200_OK,
    summary="Download an authorized attachment file",
)
def download_attachment(
    attachment_id: int = Path(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Authorize access and stream the stored file with safe download headers."""
    download = attachment_service.get_attachment_download(
        db,
        attachment_id,
        acting_user=current_user,
    )
    return FileResponse(
        path=download.file_path,
        media_type=download.content_type,
        headers=download.headers,
    )
