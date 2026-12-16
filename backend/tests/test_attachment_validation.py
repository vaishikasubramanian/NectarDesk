"""Unit tests for Stage 4.5 Checkpoint 1 attachment validation and schema safety."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.attachments import (
    DEFAULT_MAX_ATTACHMENT_SIZE_BYTES,
    MAX_ORIGINAL_FILENAME_LENGTH,
    generate_stored_filename,
    sanitize_original_filename,
    validate_attachment,
)
from app.core.exceptions import BusinessRuleError, PayloadTooLargeError
from app.models.enums import UserRole
from app.schemas.attachment import AttachmentResponse, AttachmentUploadMetadata


def test_valid_attachment_formats_and_canonical_mime_types() -> None:
    """Verify valid PDF, PNG, JPEG, TXT, CSV, and LOG synthetic payloads pass cleanly."""
    cases = [
        ("Invoice-2026.PDF", b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n", ".pdf", "application/pdf"),
        ("screenshot.PNG", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", ".png", "image/png"),
        ("photo.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF", ".jpg", "image/jpeg"),
        ("camera.JPEG", b"\xff\xd8\xff\xe1\x00\x18Exif", ".jpeg", "image/jpeg"),
        ("notes.txt", "Customer log: café — resolved ✓\n".encode("utf-8"), ".txt", "text/plain; charset=utf-8"),
        ("export.csv", b"id,status\n1,Open\n", ".csv", "text/csv; charset=utf-8"),
        ("daemon.LOG", b"2026-12-16T09:00:00Z INFO ok\n", ".log", "text/plain; charset=utf-8"),
    ]
    for filename, payload, expected_ext, expected_mime in cases:
        result = validate_attachment(filename, payload)
        assert result.original_filename == filename
        assert result.extension == expected_ext
        assert result.content_type == expected_mime
        assert result.file_size_bytes == len(payload)


def test_unsupported_extensions_rejected() -> None:
    """Verify executable, script, archive, and markup extensions are rejected."""
    for filename in (
        "payload.exe",
        "install.sh",
        "page.html",
        "vector.svg",
        "archive.zip",
        "doc.docx",
        "script.py",
    ):
        with pytest.raises(BusinessRuleError) as exc_info:
            validate_attachment(filename, b"dummy content")
        assert exc_info.value.status_code == 422
        assert exc_info.value.code == "UNSUPPORTED_ATTACHMENT_TYPE"


def test_extension_and_content_mismatch_rejected() -> None:
    """Verify spoofed extensions with mismatched magic bytes are rejected."""
    mz_exe = b"MZ\x90\x00\x03\x00\x00\x00"
    for filename, content in (
        ("spoofed.png", mz_exe),
        ("spoofed.jpg", mz_exe),
        ("spoofed.pdf", mz_exe),
        ("wrong.pdf", b"\x89PNG\r\n\x1a\npng-bytes"),
        ("wrong.png", b"%PDF-1.4\nnot-a-png"),
        ("wrong.jpeg", b"plain text pretending to be jpeg"),
    ):
        with pytest.raises(BusinessRuleError) as exc_info:
            validate_attachment(filename, content)
        assert exc_info.value.status_code == 422
        assert exc_info.value.code == "INVALID_ATTACHMENT_CONTENT"


def test_empty_files_and_max_size_limit() -> None:
    """Verify 0-byte files return 422 EMPTY_ATTACHMENT and >5 MB returns 413."""
    for filename in ("empty.pdf", "empty.png", "empty.txt"):
        with pytest.raises(BusinessRuleError) as exc_empty:
            validate_attachment(filename, b"")
        assert exc_empty.value.status_code == 422
        assert exc_empty.value.code == "EMPTY_ATTACHMENT"

    exact_limit_text = b"a" * DEFAULT_MAX_ATTACHMENT_SIZE_BYTES
    ok = validate_attachment("exact_5mb.txt", exact_limit_text)
    assert ok.file_size_bytes == DEFAULT_MAX_ATTACHMENT_SIZE_BYTES

    oversized = b"a" * (DEFAULT_MAX_ATTACHMENT_SIZE_BYTES + 1)
    with pytest.raises(PayloadTooLargeError) as exc_large:
        validate_attachment("too_big.txt", oversized)
    assert exc_large.value.status_code == 413
    assert exc_large.value.code == "ATTACHMENT_TOO_LARGE"


def test_text_invalid_utf8_and_null_bytes_rejected() -> None:
    """Verify invalid UTF-8 sequences and null bytes are rejected for TXT/CSV/LOG."""
    for ext in (".txt", ".csv", ".log"):
        with pytest.raises(BusinessRuleError) as exc_null:
            validate_attachment(f"binary{ext}", b"header\x00payload")
        assert exc_null.value.status_code == 422
        assert exc_null.value.code == "INVALID_ATTACHMENT_CONTENT"

        with pytest.raises(BusinessRuleError) as exc_utf8:
            validate_attachment(f"bad_encoding{ext}", b"\xff\xfe\xfd\x80")
        assert exc_utf8.value.status_code == 422
        assert exc_utf8.value.code == "INVALID_ATTACHMENT_CONTENT"


def test_filename_path_traversal_control_chars_and_length_limits() -> None:
    """Verify path traversal, control characters, unsafe names, and >255 length are rejected."""
    for bad_name in (
        None,
        "",
        "   ",
        ".",
        "..",
        ".pdf",
        "../../evil.png",
        "..\\..\\evil.png",
        "/etc/passwd.txt",
        "C:\\fakepath\\secret.pdf",
        "dir/sub.log",
        "bad\x00name.png",
        "header\r\ninjection.txt",
        "tab\tname.csv",
        "del\x7fname.txt",
        'quote"name.pdf',
        "stream:alt.txt",
    ):
        with pytest.raises(BusinessRuleError) as exc_name:
            sanitize_original_filename(bad_name)
        assert exc_name.value.status_code == 422
        assert exc_name.value.code == "INVALID_ATTACHMENT_FILENAME"

    max_len_name = ("a" * (MAX_ORIGINAL_FILENAME_LENGTH - 4)) + ".txt"
    assert len(max_len_name) == MAX_ORIGINAL_FILENAME_LENGTH
    clean, ext = sanitize_original_filename(max_len_name)
    assert clean == max_len_name
    assert ext == ".txt"

    too_long_name = ("a" * (MAX_ORIGINAL_FILENAME_LENGTH - 3)) + ".txt"
    assert len(too_long_name) == MAX_ORIGINAL_FILENAME_LENGTH + 1
    with pytest.raises(BusinessRuleError) as exc_len:
        sanitize_original_filename(too_long_name)
    assert exc_len.value.status_code == 422
    assert exc_len.value.code == "INVALID_ATTACHMENT_FILENAME"


def test_stored_filename_generation_and_attachment_schemas() -> None:
    """Verify UUID stored_filename generation and schema exclusion of internal storage fields."""
    stored_1 = generate_stored_filename(".PDF")
    stored_2 = generate_stored_filename(".pdf")
    assert stored_1 != stored_2
    assert stored_1.endswith(".pdf")
    assert len(stored_1) == 36

    with pytest.raises(BusinessRuleError):
        generate_stored_filename(".exe")

    meta = AttachmentUploadMetadata(comment_id=12)
    assert meta.comment_id == 12
    with pytest.raises(ValidationError):
        AttachmentUploadMetadata(comment_id=0)
    with pytest.raises(ValidationError):
        AttachmentUploadMetadata(comment_id=1, stored_filename="evil")

    stub_orm = SimpleNamespace(
        id=1,
        ticket_id=42,
        comment_id=7,
        uploaded_by_user_id=9,
        uploaded_by_user=SimpleNamespace(
            id=9,
            full_name="Test Uploader",
            role=UserRole.CUSTOMER,
            email="secret@example.com",
            password_hash="argon2-hash",
        ),
        original_filename="screenshot.png",
        stored_filename="abcdef0123456789abcdef0123456789.png",
        storage_path="/var/uploads/abcdef0123456789abcdef0123456789.png",
        content_type="image/png",
        file_size_bytes=1024,
        created_at=datetime.now(UTC),
    )
    dto = AttachmentResponse.model_validate(stub_orm)
    dumped = dto.model_dump()
    assert dumped["original_filename"] == "screenshot.png"
    assert "stored_filename" not in dumped
    assert "storage_path" not in dumped
    assert dumped["uploaded_by_user"] == {
        "id": 9,
        "full_name": "Test Uploader",
        "role": UserRole.CUSTOMER,
    }
