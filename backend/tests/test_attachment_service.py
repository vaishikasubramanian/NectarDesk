"""Service and repository tests for Stage 4.5 Checkpoint 2 (attachment_service)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

from fastapi import UploadFile
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    BusinessRuleError,
    ForbiddenError,
    NotFoundError,
    PayloadTooLargeError,
)
from app.core.security import hash_password
from app.models import (
    Company,
    TicketAttachment,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.repositories import (
    contact_repository,
    round_robin_repository,
    ticket_attachment_repository,
    ticket_comment_repository,
    ticket_repository,
    user_repository,
)
from app.schemas.comment import TicketCommentCreateRequest
from app.schemas.ticket import CustomerTicketCreateRequest, TicketStatusTransitionRequest
from app.services import attachment_service, comment_service, ticket_service

TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_upload_dir(
    monkeypatch: pytest.MonkeyPatch,
    upload_dir: Path,
    *,
    max_size_bytes: int = 5 * 1024 * 1024,
) -> Settings:
    """Configure Settings with an isolated tmp_path UPLOAD_DIR."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        UPLOAD_DIR=str(upload_dir),
        MAX_ATTACHMENT_SIZE_BYTES=max_size_bytes,
    )
    monkeypatch.setattr("app.services.attachment_service.get_settings", lambda: cfg)
    return cfg


def _make_upload(filename: str, content: bytes) -> UploadFile:
    """Create an in-memory FastAPI UploadFile wrapping synthetic bytes."""
    return UploadFile(filename=filename, file=BytesIO(content))


def _seed_attachment_fixtures(db: Session) -> dict:
    """Seed two companies, contacts, customers, two agents, lead, and an Open ticket."""
    co_a = Company(name="Att Alpha Co", is_active=True)
    co_b = Company(name="Att Beta Co", is_active=True)
    db.add_all([co_a, co_b])
    db.flush()

    pw = hash_password("AttSvc!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Att Customer A",
        email="custa@attsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="Att Customer B",
        email="custb@attsvc.com",
        password_hash=pw,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_a = contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Att Contact A",
        email="custa@attsvc.com",
    )
    contact_b = contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Att Contact B",
        email="custb@attsvc.com",
    )
    agent_1 = user_repository.create(
        db,
        company_id=None,
        full_name="Att Agent 1",
        email="agent1@attsvc.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=True,
    )
    agent_2 = user_repository.create(
        db,
        company_id=None,
        full_name="Att Agent 2",
        email="agent2@attsvc.com",
        password_hash=pw,
        role=UserRole.SUPPORT_AGENT,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Att Lead",
        email="lead@attsvc.com",
        password_hash=pw,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()

    ticket_a = ticket_service.create_ticket(
        db,
        CustomerTicketCreateRequest(
            title="Alpha Attachment Ticket",
            description="Testing attachment uploads and downloads.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.HIGH,
        ),
        acting_user=cust_a,
    )
    ticket_b = ticket_service.create_ticket(
        db,
        CustomerTicketCreateRequest(
            title="Beta Attachment Ticket",
            description="Second ticket for cross-ticket comment checks.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.LOW,
        ),
        acting_user=cust_b,
    )

    return {
        "co_a": co_a,
        "co_b": co_b,
        "cust_a": cust_a,
        "cust_b": cust_b,
        "contact_a": contact_a,
        "contact_b": contact_b,
        "agent_1": agent_1,
        "agent_2": agent_2,
        "lead": lead,
        "ticket_a": ticket_a,
        "ticket_b": ticket_b,
    }


def test_attachment_upload_download_and_internal_privacy(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify UUID upload, download headers, and repository/service internal-note isolation."""
    upload_dir = tmp_path / "uploads"
    _patch_upload_dir(monkeypatch, upload_dir)
    fx = _seed_attachment_fixtures(db_session)

    # 1. Ticket-level PDF upload by Customer A
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
    att_ticket = attachment_service.upload_attachment(
        db_session,
        fx["ticket_a"].id,
        _make_upload("invoice-2026.PDF", pdf_bytes),
        acting_user=fx["cust_a"],
    )
    assert att_ticket.ticket_id == fx["ticket_a"].id
    assert att_ticket.comment_id is None
    assert att_ticket.original_filename == "invoice-2026.PDF"
    assert att_ticket.content_type == "application/pdf"
    assert att_ticket.file_size_bytes == len(pdf_bytes)
    assert "stored_filename" not in att_ticket.model_dump()

    orm_att = ticket_attachment_repository.get_by_id(db_session, att_ticket.id)
    assert orm_att is not None
    assert orm_att.stored_filename.endswith(".pdf")
    assert orm_att.stored_filename != "invoice-2026.PDF"
    stored_path = upload_dir / orm_att.stored_filename
    assert stored_path.is_file() and stored_path.read_bytes() == pdf_bytes

    # 2. Public comment + private internal note attachments by assigned Agent 1
    pub_cmt = comment_service.add_comment(
        db_session,
        fx["ticket_a"].id,
        TicketCommentCreateRequest(body="Public log comment", is_internal=False),
        acting_user=fx["agent_1"],
    )
    priv_cmt = comment_service.add_comment(
        db_session,
        fx["ticket_a"].id,
        TicketCommentCreateRequest(body="Internal diagnostic dump", is_internal=True),
        acting_user=fx["agent_1"],
    )

    att_pub = attachment_service.upload_attachment(
        db_session,
        fx["ticket_a"].id,
        _make_upload("diagnostic.log", b"2026-12-16 INFO ok\n"),
        acting_user=fx["agent_1"],
        comment_id=pub_cmt.id,
    )
    att_priv = attachment_service.upload_attachment(
        db_session,
        fx["ticket_a"].id,
        _make_upload("internal-trace.txt", b"secret internal stacktrace"),
        acting_user=fx["agent_1"],
        comment_id=priv_cmt.id,
    )

    # Repository and service listing: Customer sees 2 (ticket-level + public); Staff sees 3
    repo_cust_items, repo_cust_total = ticket_attachment_repository.list_for_ticket(
        db_session, fx["ticket_a"].id, include_internal=False
    )
    assert repo_cust_total == 2
    assert {a.id for a in repo_cust_items} == {att_ticket.id, att_pub.id}

    svc_cust_list = attachment_service.list_attachments(
        db_session, fx["ticket_a"].id, acting_user=fx["cust_a"]
    )
    assert svc_cust_list.total == 2
    assert {a.id for a in svc_cust_list.items} == {att_ticket.id, att_pub.id}

    svc_staff_list = attachment_service.list_attachments(
        db_session, fx["ticket_a"].id, acting_user=fx["lead"]
    )
    assert svc_staff_list.total == 3
    assert {a.id for a in svc_staff_list.items} == {att_ticket.id, att_pub.id, att_priv.id}

    # Customer cannot attach to internal note or download internal-note attachment -> 403
    with pytest.raises(ForbiddenError):
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("attempt.txt", b"hello"),
            acting_user=fx["cust_a"],
            comment_id=priv_cmt.id,
        )
    with pytest.raises(ForbiddenError):
        attachment_service.get_attachment_download(
            db_session, att_priv.id, acting_user=fx["cust_a"]
        )

    # Download checks: UUID path resolved, sanitized name, server content type, nosniff
    dl_cust = attachment_service.get_attachment_download(
        db_session, att_ticket.id, acting_user=fx["cust_a"]
    )
    assert dl_cust.file_path == stored_path.resolve()
    assert dl_cust.original_filename == "invoice-2026.PDF"
    assert dl_cust.content_type == "application/pdf"
    assert dl_cust.headers["X-Content-Type-Options"] == "nosniff"
    assert 'filename="invoice-2026.PDF"' in dl_cust.headers["Content-Disposition"]

    dl_staff = attachment_service.get_attachment_download(
        db_session, att_priv.id, acting_user=fx["agent_1"]
    )
    assert dl_staff.original_filename == "internal-trace.txt"
    assert dl_staff.headers["X-Content-Type-Options"] == "nosniff"


def test_attachment_access_control_comment_ownership_and_lifecycle_rules(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify cross-company, unassigned-agent, cross-ticket comment, and Resolved/Closed rules."""
    upload_dir = tmp_path / "uploads"
    _patch_upload_dir(monkeypatch, upload_dir)
    fx = _seed_attachment_fixtures(db_session)

    # Seed one valid attachment by Customer A and a comment on Ticket B
    att_a = attachment_service.upload_attachment(
        db_session,
        fx["ticket_a"].id,
        _make_upload("ok.png", b"\x89PNG\r\n\x1a\npng-payload"),
        acting_user=fx["cust_a"],
    )
    cmt_b = comment_service.add_comment(
        db_session,
        fx["ticket_b"].id,
        TicketCommentCreateRequest(body="Ticket B comment", is_internal=False),
        acting_user=fx["cust_b"],
    )

    # Cross-company Customer B denied upload, list, and download -> 403
    with pytest.raises(ForbiddenError):
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("intrude.txt", b"nope"),
            acting_user=fx["cust_b"],
        )
    with pytest.raises(ForbiddenError):
        attachment_service.list_attachments(
            db_session, fx["ticket_a"].id, acting_user=fx["cust_b"]
        )
    with pytest.raises(ForbiddenError):
        attachment_service.get_attachment_download(
            db_session, att_a.id, acting_user=fx["cust_b"]
        )

    # Unassigned Support Agent (agent_2) denied upload, list, and download -> 403
    with pytest.raises(ForbiddenError):
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("unassigned.txt", b"nope"),
            acting_user=fx["agent_2"],
        )
    with pytest.raises(ForbiddenError):
        attachment_service.list_attachments(
            db_session, fx["ticket_a"].id, acting_user=fx["agent_2"]
        )
    with pytest.raises(ForbiddenError):
        attachment_service.get_attachment_download(
            db_session, att_a.id, acting_user=fx["agent_2"]
        )

    # Comment belonging to Ticket B rejected when uploading to Ticket A -> 422 COMMENT_TICKET_MISMATCH
    with pytest.raises(BusinessRuleError) as exc_mismatch:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("cross-cmt.txt", b"hello"),
            acting_user=fx["lead"],
            comment_id=cmt_b.id,
        )
    assert exc_mismatch.value.code == "COMMENT_TICKET_MISMATCH"

    # Missing comment_id -> 404
    with pytest.raises(NotFoundError):
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("missing-cmt.txt", b"hello"),
            acting_user=fx["lead"],
            comment_id=99999999,
        )

    # Resolve ticket -> Customer upload rejected with 422 TICKET_RESOLVED_REOPEN_REQUIRED
    ticket_service.transition_ticket_status(
        db_session,
        fx["ticket_a"].id,
        TicketStatusTransitionRequest(version=1, status=TicketStatus.RESOLVED),
        acting_user=fx["agent_1"],
    )
    with pytest.raises(BusinessRuleError) as exc_res:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("after-resolve.txt", b"still broken"),
            acting_user=fx["cust_a"],
        )
    assert exc_res.value.code == "TICKET_RESOLVED_REOPEN_REQUIRED"

    # Expire Resolved > 7 days -> upload lazily auto-closes ticket and raises 422 TICKET_CLOSED
    orm_t = ticket_repository.get_by_id(db_session, fx["ticket_a"].id, populate_existing=True)
    assert orm_t is not None
    orm_t.resolved_at = datetime.now(UTC) - timedelta(days=8)
    db_session.commit()

    with pytest.raises(BusinessRuleError) as exc_closed:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("after-expiry.txt", b"late upload"),
            acting_user=fx["lead"],
        )
    assert exc_closed.value.code == "TICKET_CLOSED"
    closed_t = ticket_repository.get_by_id(db_session, fx["ticket_a"].id, populate_existing=True)
    assert closed_t is not None and closed_t.status == TicketStatus.CLOSED.value


def test_attachment_bounded_streaming_content_failures_and_cleanup_safety(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify bounded streaming, write/DB rollback cleanup, pre-existing preservation, and missing 404."""
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    preexisting_file = upload_dir / "keep-existing.txt"
    preexisting_file.write_bytes(b"preexisting content")

    _patch_upload_dir(monkeypatch, upload_dir, max_size_bytes=1024)
    fx = _seed_attachment_fixtures(db_session)

    # 1. Oversized streaming cap: verify read stops at max_size_bytes + 1 without reading full stream
    class _CountingStream:
        def __init__(self, total_bytes: int) -> None:
            self.remaining = total_bytes
            self.bytes_read = 0

        def seekable(self) -> bool:
            return False

        def read(self, n: int = -1) -> bytes:
            if self.remaining <= 0 or n == 0:
                return b""
            take = self.remaining if n < 0 else min(n, self.remaining)
            self.remaining -= take
            self.bytes_read += take
            return b"x" * take

    huge_stream = _CountingStream(total_bytes=10 * 1024 * 1024)
    huge_upload = UploadFile(filename="huge.txt", file=huge_stream)  # type: ignore[arg-type]
    with pytest.raises(PayloadTooLargeError) as exc_huge:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            huge_upload,
            acting_user=fx["cust_a"],
        )
    assert exc_huge.value.code == "ATTACHMENT_TOO_LARGE"
    assert huge_stream.bytes_read == 1025  # capped strictly at max_size_bytes + 1

    # 2. Empty file & spoofed extension/content mismatch -> rejected without leaving files
    with pytest.raises(BusinessRuleError) as exc_empty:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("empty.txt", b""),
            acting_user=fx["cust_a"],
        )
    assert exc_empty.value.code == "EMPTY_ATTACHMENT"

    with pytest.raises(BusinessRuleError) as exc_spoof:
        attachment_service.upload_attachment(
            db_session,
            fx["ticket_a"].id,
            _make_upload("malware.png", b"MZ\x90\x00not-a-png"),
            acting_user=fx["cust_a"],
        )
    assert exc_spoof.value.code == "INVALID_ATTACHMENT_CONTENT"
    assert list(upload_dir.iterdir()) == [preexisting_file]

    # 3. Filesystem write failure leaves zero DB rows, zero temp files, and keeps preexisting_file
    def _fail_write(*_args, **_kwargs) -> int:
        raise OSError("Simulated disk full error")

    with monkeypatch.context() as mp:
        mp.setattr("app.services.attachment_service.os.write", _fail_write)
        with pytest.raises(AppError) as exc_fs:
            attachment_service.upload_attachment(
                db_session,
                fx["ticket_a"].id,
                _make_upload("disk-fail.txt", b"valid text payload"),
                acting_user=fx["cust_a"],
            )
        assert exc_fs.value.code == "ATTACHMENT_STORAGE_ERROR"

    assert list(upload_dir.iterdir()) == [preexisting_file]
    assert (
        db_session.scalar(
            select(func.count(TicketAttachment.id)).where(
                TicketAttachment.ticket_id == fx["ticket_a"].id
            )
        )
        == 0
    )

    # 4. DB failure after atomic disk write removes ONLY the newly written file (never preexisting_file)
    def _fail_db_insert(*_args, **_kwargs):
        raise RuntimeError("Simulated DB commit failure")

    with monkeypatch.context() as mp:
        mp.setattr(
            "app.services.attachment_service.ticket_attachment_repository.create",
            _fail_db_insert,
        )
        with pytest.raises(RuntimeError, match="Simulated DB commit failure"):
            attachment_service.upload_attachment(
                db_session,
                fx["ticket_a"].id,
                _make_upload("db-fail.txt", b"valid text payload"),
                acting_user=fx["cust_a"],
            )

    assert list(upload_dir.iterdir()) == [preexisting_file]
    assert preexisting_file.read_bytes() == b"preexisting content"

    # 5. Missing file on disk during download raises safe 404 without revealing path or UUID name
    ok_att = attachment_service.upload_attachment(
        db_session,
        fx["ticket_a"].id,
        _make_upload("vanishing.txt", b"temporary file"),
        acting_user=fx["cust_a"],
    )
    orm_vanishing = ticket_attachment_repository.get_by_id(db_session, ok_att.id)
    assert orm_vanishing is not None
    uuid_name = orm_vanishing.stored_filename
    (upload_dir / uuid_name).unlink()

    with pytest.raises(NotFoundError) as exc_missing:
        attachment_service.get_attachment_download(
            db_session, ok_att.id, acting_user=fx["cust_a"]
        )
    assert exc_missing.value.code == "ATTACHMENT_FILE_MISSING"
    assert str(upload_dir) not in exc_missing.value.message
    assert uuid_name not in exc_missing.value.message
