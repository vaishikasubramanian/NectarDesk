"""Reusable attachment filename, size, extension, and content validation utilities."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from app.core.exceptions import BusinessRuleError, PayloadTooLargeError

DEFAULT_MAX_ATTACHMENT_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB

ALLOWED_ATTACHMENT_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".txt", ".csv", ".log"}
)

CANONICAL_CONTENT_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
}

_BINARY_MAGIC_PREFIXES: dict[str, bytes] = {
    ".pdf": b"%PDF-",
    ".png": b"\x89PNG\r\n\x1a\n",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
}

_TEXT_EXTENSIONS: frozenset[str] = frozenset({".txt", ".csv", ".log"})
_UNSAFE_FILENAME_CHARS: frozenset[str] = frozenset({'<', '>', ':', '"', '/', '\\', '|', '?', '*'})
MAX_ORIGINAL_FILENAME_LENGTH = 255


@dataclass(frozen=True)
class ValidatedAttachment:
    """Server-verified attachment metadata safe for persistence and response serialization."""

    original_filename: str
    extension: str
    content_type: str
    file_size_bytes: int


def sanitize_original_filename(raw_filename: str | None) -> tuple[str, str]:
    """Validate and normalize an uploaded filename, returning (filename, lower_ext).

    Rejects empty names, path traversal separators, control characters, unsafe
    filesystem/header characters, missing stem/extension, unsupported extensions,
    and filenames exceeding 255 characters.
    """
    if raw_filename is None or not raw_filename.strip():
        raise BusinessRuleError(
            "Attachment filename is required.",
            code="INVALID_ATTACHMENT_FILENAME",
        )

    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_filename):
        raise BusinessRuleError(
            "Attachment filename contains invalid control characters.",
            code="INVALID_ATTACHMENT_FILENAME",
        )

    cleaned = raw_filename.strip()
    if any(ch in _UNSAFE_FILENAME_CHARS for ch in cleaned) or cleaned in {".", ".."}:
        raise BusinessRuleError(
            "Attachment filename contains disallowed path or special characters.",
            code="INVALID_ATTACHMENT_FILENAME",
        )

    if len(cleaned) > MAX_ORIGINAL_FILENAME_LENGTH:
        raise BusinessRuleError(
            f"Attachment filename must not exceed {MAX_ORIGINAL_FILENAME_LENGTH} characters.",
            code="INVALID_ATTACHMENT_FILENAME",
        )

    parsed = Path(cleaned)
    ext = parsed.suffix.lower()
    stem = parsed.stem.strip()
    if not stem or not ext:
        raise BusinessRuleError(
            "Attachment filename must include both a name and file extension.",
            code="INVALID_ATTACHMENT_FILENAME",
        )

    if ext not in ALLOWED_ATTACHMENT_EXTENSIONS:
        raise BusinessRuleError(
            f"Unsupported attachment extension '{ext}'. Allowed: PDF, PNG, JPG, JPEG, TXT, CSV, LOG.",
            code="UNSUPPORTED_ATTACHMENT_TYPE",
        )

    return cleaned, ext


def validate_attachment_content(
    content: bytes,
    *,
    extension: str,
    max_size_bytes: int = DEFAULT_MAX_ATTACHMENT_SIZE_BYTES,
) -> str:
    """Validate non-empty size limit and actual magic-byte or UTF-8 content.

    Returns the server-verified canonical MIME content type.
    """
    if max_size_bytes <= 0:
        raise ValueError("max_size_bytes must be a positive integer.")

    ext = extension.lower()
    if ext not in ALLOWED_ATTACHMENT_EXTENSIONS:
        raise BusinessRuleError(
            f"Unsupported attachment extension '{ext}'.",
            code="UNSUPPORTED_ATTACHMENT_TYPE",
        )

    size = len(content)
    if size == 0:
        raise BusinessRuleError(
            "Attachment file cannot be empty.",
            code="EMPTY_ATTACHMENT",
        )
    if size > max_size_bytes:
        raise PayloadTooLargeError(
            f"Attachment exceeds maximum allowed size of {max_size_bytes} bytes.",
            code="ATTACHMENT_TOO_LARGE",
        )

    magic_prefix = _BINARY_MAGIC_PREFIXES.get(ext)
    if magic_prefix is not None:
        if not content.startswith(magic_prefix):
            raise BusinessRuleError(
                f"File content does not match the declared '{ext}' format.",
                code="INVALID_ATTACHMENT_CONTENT",
            )
    elif ext in _TEXT_EXTENSIONS:
        if b"\x00" in content:
            raise BusinessRuleError(
                "Text attachment must not contain binary null bytes.",
                code="INVALID_ATTACHMENT_CONTENT",
            )
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BusinessRuleError(
                "Text attachment must be valid UTF-8.",
                code="INVALID_ATTACHMENT_CONTENT",
            ) from exc

    return CANONICAL_CONTENT_TYPES[ext]


def validate_attachment(
    raw_filename: str | None,
    content: bytes,
    *,
    max_size_bytes: int = DEFAULT_MAX_ATTACHMENT_SIZE_BYTES,
) -> ValidatedAttachment:
    """Run full filename, size, extension, and content validation on an upload."""
    safe_filename, ext = sanitize_original_filename(raw_filename)
    verified_content_type = validate_attachment_content(
        content,
        extension=ext,
        max_size_bytes=max_size_bytes,
    )
    return ValidatedAttachment(
        original_filename=safe_filename,
        extension=ext,
        content_type=verified_content_type,
        file_size_bytes=len(content),
    )


def generate_stored_filename(extension: str) -> str:
    """Generate a collision-resistant server-side UUID filename with safe extension."""
    ext = extension.lower()
    if ext not in ALLOWED_ATTACHMENT_EXTENSIONS:
        raise BusinessRuleError(
            f"Unsupported attachment extension '{ext}'.",
            code="UNSUPPORTED_ATTACHMENT_TYPE",
        )
    return f"{uuid4().hex}{ext}"
