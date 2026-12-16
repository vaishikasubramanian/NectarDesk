"""Secure attachment upload, listing, and authorized download services."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
import os
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.attachments import (
    generate_stored_filename,
    sanitize_original_filename,
    validate_attachment,
)
from app.core.config import PROJECT_ROOT, get_settings
from app.core.exceptions import (
    AppError,
    BusinessRuleError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
)
from app.models.enums import TicketStatus, UserRole
from app.models.ticket_comment import TicketComment
from app.models.user import User
from app.repositories import ticket_attachment_repository, ticket_repository
from app.schemas.attachment import AttachmentResponse, AttachmentUploadMetadata
from app.schemas.common import PaginatedResponse, PaginationParams
from app.services import sla_service, ticket_service

_READ_CHUNK_SIZE = 64 * 1024  # 64 KB bounded streaming chunk


@dataclass(frozen=True)
class AttachmentDownload:
    """Authorized attachment file descriptor and safe download HTTP headers."""

    file_path: Path
    original_filename: str
    content_type: str
    file_size_bytes: int
    headers: dict[str, str]


def _resolve_upload_dir(*, create: bool = False) -> Path:
    """Resolve configured UPLOAD_DIR cleanly without exposing or allowing traversal."""
    settings = get_settings()
    raw_dir = Path(settings.UPLOAD_DIR)
    resolved = (
        raw_dir.resolve()
        if raw_dir.is_absolute()
        else (PROJECT_ROOT / raw_dir).resolve()
    )
    if create:
        resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _resolve_safe_storage_path(upload_dir: Path, stored_filename: str) -> Path:
    """Resolve stored_filename inside upload_dir and reject any path escape."""
    if (
        not stored_filename
        or "/" in stored_filename
        or "\\" in stored_filename
        or ".." in stored_filename
    ):
        raise NotFoundError("Attachment file not found.", code="ATTACHMENT_FILE_MISSING")

    base_dir = upload_dir.resolve()
    candidate = (base_dir / stored_filename).resolve()
    if candidate.parent != base_dir:
        raise NotFoundError("Attachment file not found.", code="ATTACHMENT_FILE_MISSING")
    return candidate


def _build_content_disposition(filename: str) -> str:
    """Build a safe Content-Disposition attachment header supporting ASCII and UTF-8 names."""
    ascii_fallback = "".join(
        ch if 32 <= ord(ch) < 127 and ch not in {'"', "\\", ";"} else "_"
        for ch in filename
    ).strip() or "attachment"
    if ascii_fallback == filename:
        return f'attachment; filename="{ascii_fallback}"'
    encoded = quote(filename, safe="")
    return f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{encoded}"


def _read_upload_bounded(
    upload_file: UploadFile,
    *,
    max_size_bytes: int,
) -> bytes:
    """Stream an UploadFile up to max_size_bytes + 1 bytes to prevent unbounded memory use."""
    if max_size_bytes <= 0:
        raise ValueError("max_size_bytes must be a positive integer.")

    file_obj = upload_file.file
    if hasattr(file_obj, "seekable") and file_obj.seekable():
        file_obj.seek(0)

    chunks: list[bytes] = []
    total_read = 0
    remaining_cap = max_size_bytes + 1

    while remaining_cap > 0:
        chunk = file_obj.read(min(_READ_CHUNK_SIZE, remaining_cap))
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray)):
            raise BusinessRuleError(
                "Attachment payload must be binary stream data.",
                code="INVALID_ATTACHMENT_CONTENT",
            )
        chunk_bytes = bytes(chunk)
        chunks.append(chunk_bytes)
        total_read += len(chunk_bytes)
        remaining_cap -= len(chunk_bytes)
        if total_read > max_size_bytes:
            raise PayloadTooLargeError(
                f"Attachment exceeds maximum allowed size of {max_size_bytes} bytes.",
                code="ATTACHMENT_TOO_LARGE",
            )

    return b"".join(chunks)


def _write_file_atomically(
    upload_dir: Path,
    *,
    extension: str,
    content: bytes,
) -> tuple[str, Path]:
    """Write validated content atomically using an exclusive temp file and UUID target name."""
    for _ in range(5):
        stored_filename = generate_stored_filename(extension)
        target_path = _resolve_safe_storage_path(upload_dir, stored_filename)
        if target_path.exists():
            continue

        temp_path = upload_dir / f".tmp-{uuid4().hex}"
        try:
            fd = os.open(
                temp_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
            )
            try:
                view = memoryview(content)
                offset = 0
                while offset < len(content):
                    written = os.write(fd, view[offset:])
                    if written <= 0:
                        raise OSError("Short write while saving attachment.")
                    offset += written
                os.fsync(fd)
            finally:
                os.close(fd)

            if target_path.exists():
                with suppress(OSError):
                    temp_path.unlink()
                continue

            os.replace(temp_path, target_path)
            return stored_filename, target_path
        except Exception as exc:
            with suppress(OSError):
                temp_path.unlink()
            if isinstance(exc, AppError):
                raise
            raise AppError(
                "Failed to persist attachment file.",
                code="ATTACHMENT_STORAGE_ERROR",
            ) from exc

    raise AppError(
        "Failed to allocate unique attachment storage filename.",
        code="ATTACHMENT_STORAGE_ERROR",
    )


def upload_attachment(
    db: Session,
    ticket_id: int,
    upload_file: UploadFile,
    *,
    acting_user: User,
    comment_id: int | None = None,
) -> AttachmentResponse:
    """Validate access, ticket state, optional comment ownership, and file content, then store."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot upload attachments.",
            code="INACTIVE_USER",
        )

    if comment_id is not None:
        AttachmentUploadMetadata(comment_id=comment_id)

    target_path: Path | None = None
    created_target_file = False
    try:
        ticket = ticket_repository.get_by_id_for_update(
            db,
            ticket_id,
            with_relations=True,
        )
        if ticket is None:
            db.rollback()
            raise NotFoundError("Ticket not found.")

        ticket_service.assert_ticket_access(db, ticket, acting_user)

        now = sla_service.utc_now()
        ticket_service.auto_close_if_expired(db, ticket, now=now)

        if ticket.status == TicketStatus.CLOSED.value:
            db.rollback()
            raise BusinessRuleError(
                "Attachments cannot be added to a Closed ticket.",
                code="TICKET_CLOSED",
            )

        if (
            acting_user.role == UserRole.CUSTOMER.value
            and ticket.status == TicketStatus.RESOLVED.value
        ):
            db.rollback()
            raise BusinessRuleError(
                "Reopen this resolved ticket before adding an attachment.",
                code="TICKET_RESOLVED_REOPEN_REQUIRED",
            )

        if comment_id is not None:
            comment = db.scalar(
                select(TicketComment).where(TicketComment.id == comment_id)
            )
            if comment is None:
                db.rollback()
                raise NotFoundError("Comment not found.")
            if comment.ticket_id != ticket.id:
                db.rollback()
                raise BusinessRuleError(
                    "Comment does not belong to this ticket.",
                    code="COMMENT_TICKET_MISMATCH",
                )
            if acting_user.role == UserRole.CUSTOMER.value and comment.is_internal:
                db.rollback()
                raise ForbiddenError(
                    "Customers cannot attach files to private internal notes.",
                    code="INSUFFICIENT_PERMISSIONS",
                )

        # Validate filename before buffering stream bytes
        sanitize_original_filename(upload_file.filename)
        settings = get_settings()
        content = _read_upload_bounded(
            upload_file,
            max_size_bytes=settings.MAX_ATTACHMENT_SIZE_BYTES,
        )
        validated = validate_attachment(
            upload_file.filename,
            content,
            max_size_bytes=settings.MAX_ATTACHMENT_SIZE_BYTES,
        )

        upload_dir = _resolve_upload_dir(create=True)
        stored_filename, target_path = _write_file_atomically(
            upload_dir,
            extension=validated.extension,
            content=content,
        )
        created_target_file = True

        attachment = ticket_attachment_repository.create(
            db,
            ticket_id=ticket.id,
            comment_id=comment_id,
            uploaded_by_user_id=acting_user.id,
            original_filename=validated.original_filename,
            stored_filename=stored_filename,
            content_type=validated.content_type,
            file_size_bytes=validated.file_size_bytes,
            created_at=now,
        )
        db.commit()
    except Exception:
        db.rollback()
        if created_target_file and target_path is not None:
            with suppress(OSError):
                target_path.unlink()
        raise

    reloaded = ticket_attachment_repository.get_by_id(
        db,
        attachment.id,
        with_relations=True,
    )
    if reloaded is None:
        raise NotFoundError("Attachment not found.")
    return AttachmentResponse.model_validate(reloaded)


def list_attachments(
    db: Session,
    ticket_id: int,
    *,
    acting_user: User,
    limit: int = 50,
    offset: int = 0,
) -> PaginatedResponse[AttachmentResponse]:
    """List attachments for an accessible ticket, hiding internal-comment files from Customers."""
    ticket = ticket_repository.get_by_id(db, ticket_id, with_relations=True)
    if ticket is None:
        raise NotFoundError("Ticket not found.")

    ticket_service.assert_ticket_access(db, ticket, acting_user)

    pagination = PaginationParams(limit=limit, offset=offset)
    include_internal = acting_user.role != UserRole.CUSTOMER.value
    items, total = ticket_attachment_repository.list_for_ticket(
        db,
        ticket.id,
        include_internal=include_internal,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[AttachmentResponse](
        items=[AttachmentResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_attachment_download(
    db: Session,
    attachment_id: int,
    *,
    acting_user: User,
) -> AttachmentDownload:
    """Authorize and resolve an attachment's UUID disk file and safe download headers."""
    attachment = ticket_attachment_repository.get_by_id(
        db,
        attachment_id,
        with_relations=True,
    )
    if attachment is None or attachment.ticket is None:
        raise NotFoundError("Attachment not found.")

    ticket_service.assert_ticket_access(db, attachment.ticket, acting_user)

    if (
        acting_user.role == UserRole.CUSTOMER.value
        and attachment.comment is not None
        and attachment.comment.is_internal
    ):
        raise ForbiddenError(
            "You do not have permission to access this attachment.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    upload_dir = _resolve_upload_dir(create=False)
    file_path = _resolve_safe_storage_path(upload_dir, attachment.stored_filename)
    if not file_path.is_file():
        raise NotFoundError(
            "Attachment file could not be found.",
            code="ATTACHMENT_FILE_MISSING",
        )

    return AttachmentDownload(
        file_path=file_path,
        original_filename=attachment.original_filename,
        content_type=attachment.content_type,
        file_size_bytes=attachment.file_size_bytes,
        headers={
            "Content-Disposition": _build_content_disposition(
                attachment.original_filename
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )
