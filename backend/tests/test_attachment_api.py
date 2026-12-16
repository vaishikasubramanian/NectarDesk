"""HTTP integration, privacy, and security tests for Stage 4.5 Attachment API routes."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import (
    Company,
    TicketAttachment,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)
from app.repositories import (
    contact_repository,
    round_robin_repository,
    ticket_attachment_repository,
    ticket_repository,
    user_repository,
)
from app.schemas.comment import TicketCommentCreateRequest
from app.schemas.ticket import TicketCreateRequest, TicketStatusTransitionRequest
from app.services import comment_service, ticket_service

TEST_SECRET_KEY = "attachment-api-jwt-secret-key-at-least-48-chars"
TEST_INVITATION_PEPPER = "attachment-api-pepper-secret-at-least-48-chars"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_attachment_api_settings(
    monkeypatch: pytest.MonkeyPatch,
    upload_dir: Path,
    *,
    max_size_bytes: int = 5 * 1024 * 1024,
) -> Settings:
    """Isolate settings across security, auth, main, and attachment service."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ACCESS_TOKEN_EXPIRE_MINUTES=60,
        UPLOAD_DIR=str(upload_dir),
        MAX_ATTACHMENT_SIZE_BYTES=max_size_bytes,
    )
    monkeypatch.setattr("app.core.security.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.auth_service.get_settings", lambda: cfg)
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)
    monkeypatch.setattr("app.services.attachment_service.get_settings", lambda: cfg)
    return cfg


@pytest.fixture()
def upload_dir(tmp_path: Path) -> Path:
    """Return an isolated temporary directory for uploaded files."""
    path = tmp_path / "uploads"
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    upload_dir: Path,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient backed by rollback-isolated nectardesk_test_db."""
    _patch_attachment_api_settings(monkeypatch, upload_dir)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_header(user: User) -> dict[str, str]:
    """Build a Bearer authorization header for a persisted test user."""
    token = create_access_token(
        user_id=user.id,
        role=user.role,
        company_id=user.company_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_actors_and_tickets(db: Session) -> dict:
    """Seed two companies, customers, assigned/unassigned agents, lead, admin, and two tickets."""
    co_a = Company(name="Attach API Alpha", domain="attalpha.com", is_active=True)
    co_b = Company(name="Attach API Beta", domain="attbeta.com", is_active=True)
    db.add_all([co_a, co_b])
    db.flush()

    pw_hash = hash_password("AttachApi!123")
    cust_a = user_repository.create(
        db,
        company_id=co_a.id,
        full_name="Alpha Customer",
        email="cust-a@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    cust_b = user_repository.create(
        db,
        company_id=co_b.id,
        full_name="Beta Customer",
        email="cust-b@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.CUSTOMER,
        is_available_for_assignment=False,
    )
    contact_repository.create(
        db,
        company_id=co_a.id,
        user_id=cust_a.id,
        full_name="Alpha Contact",
        email="cust-a@attachapi.com",
    )
    contact_repository.create(
        db,
        company_id=co_b.id,
        user_id=cust_b.id,
        full_name="Beta Contact",
        email="cust-b@attachapi.com",
    )
    agent_assigned = user_repository.create(
        db,
        company_id=None,
        full_name="Assigned Agent",
        email="agent1@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=True,
    )
    agent_unassigned = user_repository.create(
        db,
        company_id=None,
        full_name="Unassigned Agent",
        email="agent2@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.SUPPORT_AGENT,
        is_active=True,
        is_available_for_assignment=False,
    )
    lead = user_repository.create(
        db,
        company_id=None,
        full_name="Lead Reviewer",
        email="lead@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.TEAM_LEAD,
        is_available_for_assignment=False,
    )
    admin = user_repository.create(
        db,
        company_id=None,
        full_name="Admin Reviewer",
        email="admin@attachapi.com",
        password_hash=pw_hash,
        role=UserRole.ADMIN,
        is_available_for_assignment=False,
    )

    rr = round_robin_repository.get_state_for_update(db)
    round_robin_repository.update_last_assigned(db, rr, None, updated_at=datetime.now(UTC))
    db.commit()

    # Only agent_assigned is available -> both tickets assign deterministically to agent_assigned
    ticket_a = ticket_service.create_ticket(
        db,
        TicketCreateRequest(
            title="Attachment API Ticket A",
            description="Ticket for Company A attachment tests.",
            category=TicketCategory.TECHNICAL,
            priority=TicketPriority.MEDIUM,
        ),
        acting_user=cust_a,
    )
    ticket_b = ticket_service.create_ticket(
        db,
        TicketCreateRequest(
            title="Attachment API Ticket B",
            description="Ticket for Company B attachment tests.",
            category=TicketCategory.GENERAL,
            priority=TicketPriority.LOW,
        ),
        acting_user=cust_b,
    )

    return {
        "cust_a": cust_a,
        "cust_b": cust_b,
        "agent_assigned": agent_assigned,
        "agent_unassigned": agent_unassigned,
        "lead": lead,
        "admin": admin,
        "ticket_a": ticket_a,
        "ticket_b": ticket_b,
    }


def test_attachment_api_uploads_listing_privacy_and_downloads(
    api_client: TestClient,
    db_session: Session,
    upload_dir: Path,
) -> None:
    """Verify PDF/PNG/JPEG/TXT/Unicode multipart uploads, listing privacy, and download headers."""
    fx = _seed_actors_and_tickets(db_session)
    tid_a = fx["ticket_a"].id

    pub_cmt = comment_service.add_comment(
        db_session,
        tid_a,
        TicketCommentCreateRequest(body="Public reply for attachment", is_internal=False),
        acting_user=fx["agent_assigned"],
    )
    priv_cmt = comment_service.add_comment(
        db_session,
        tid_a,
        TicketCommentCreateRequest(body="Internal staff note", is_internal=True),
        acting_user=fx["agent_assigned"],
    )

    # 1. PDF upload (client lies with text/html MIME -> server ignores and sets application/pdf)
    pdf_bytes = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n"
    r_pdf = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("invoice report.PDF", pdf_bytes, "text/html")},
    )
    assert r_pdf.status_code == 201
    pdf_json = r_pdf.json()
    assert pdf_json["ticket_id"] == tid_a
    assert pdf_json["comment_id"] is None
    assert pdf_json["original_filename"] == "invoice report.PDF"
    assert pdf_json["content_type"] == "application/pdf"
    assert pdf_json["file_size_bytes"] == len(pdf_bytes)
    assert "stored_filename" not in pdf_json
    assert str(upload_dir) not in r_pdf.text

    # 2. PNG upload with spaces in filename on public comment
    png_bytes = b"\x89PNG\r\n\x1a\npng-binary-body"
    r_png = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["agent_assigned"]),
        data={"comment_id": str(pub_cmt.id)},
        files={"file": ("my screenshot 01.png", png_bytes, "application/octet-stream")},
    )
    assert r_png.status_code == 201
    png_json = r_png.json()
    assert png_json["comment_id"] == pub_cmt.id
    assert png_json["content_type"] == "image/png"
    assert png_json["original_filename"] == "my screenshot 01.png"

    # 3. JPEG upload by Admin on ticket level
    jpg_bytes = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    r_jpg = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["admin"]),
        files={"file": ("photo.jpg", jpg_bytes, "application/octet-stream")},
    )
    assert r_jpg.status_code == 201
    assert r_jpg.json()["content_type"] == "image/jpeg"

    # 4. UTF-8 Unicode text upload attached to private internal comment by Lead
    txt_bytes = "Diagnostics log entry — ok\n".encode("utf-8")
    unicode_name = "résumé notes.txt"
    r_txt = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        data={"comment_id": str(priv_cmt.id)},
        files={"file": (unicode_name, txt_bytes, "text/plain")},
    )
    assert r_txt.status_code == 201
    txt_json = r_txt.json()
    assert txt_json["comment_id"] == priv_cmt.id
    assert txt_json["original_filename"] == unicode_name
    assert txt_json["content_type"] == "text/plain; charset=utf-8"

    # Verify stored_filename / UUID never appear in listing JSON
    orm_pdf = ticket_attachment_repository.get_by_id(db_session, pdf_json["id"])
    orm_txt = ticket_attachment_repository.get_by_id(db_session, txt_json["id"])
    assert orm_pdf is not None and orm_txt is not None
    assert orm_pdf.stored_filename != "invoice report.PDF"
    assert (upload_dir / orm_pdf.stored_filename).read_bytes() == pdf_bytes
    assert (upload_dir / orm_txt.stored_filename).read_bytes() == txt_bytes

    # 5. Customer listing hides internal-comment attachment (sees 3 of 4), pagination honored
    r_list_cust = api_client.get(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
    )
    assert r_list_cust.status_code == 200
    cust_list = r_list_cust.json()
    assert cust_list["total"] == 3
    cust_ids = {item["id"] for item in cust_list["items"]}
    assert cust_ids == {pdf_json["id"], png_json["id"], r_jpg.json()["id"]}
    assert txt_json["id"] not in cust_ids
    assert orm_pdf.stored_filename not in r_list_cust.text
    assert orm_txt.stored_filename not in r_list_cust.text
    assert str(upload_dir) not in r_list_cust.text

    r_list_paged = api_client.get(
        f"/api/v1/tickets/{tid_a}/attachments?limit=2&offset=1",
        headers=_auth_header(fx["lead"]),
    )
    assert r_list_paged.status_code == 200
    assert r_list_paged.json()["total"] == 4
    assert len(r_list_paged.json()["items"]) == 2
    assert r_list_paged.json()["limit"] == 2
    assert r_list_paged.json()["offset"] == 1

    # 6. Download tests: headers, binary/Unicode content-disposition, and no UUID/path leakage
    r_dl_pdf = api_client.get(
        f"/api/v1/attachments/{pdf_json['id']}/download",
        headers=_auth_header(fx["cust_a"]),
    )
    assert r_dl_pdf.status_code == 200
    assert r_dl_pdf.content == pdf_bytes
    assert r_dl_pdf.headers["content-type"] == "application/pdf"
    assert r_dl_pdf.headers["x-content-type-options"] == "nosniff"
    assert 'filename="invoice report.PDF"' in r_dl_pdf.headers["content-disposition"]
    assert orm_pdf.stored_filename not in r_dl_pdf.headers["content-disposition"]

    r_dl_png = api_client.get(
        f"/api/v1/attachments/{png_json['id']}/download",
        headers=_auth_header(fx["cust_a"]),
    )
    assert r_dl_png.status_code == 200
    assert r_dl_png.content == png_bytes
    assert r_dl_png.headers["content-type"] == "image/png"
    assert 'filename="my screenshot 01.png"' in r_dl_png.headers["content-disposition"]

    r_dl_unicode = api_client.get(
        f"/api/v1/attachments/{txt_json['id']}/download",
        headers=_auth_header(fx["agent_assigned"]),
    )
    assert r_dl_unicode.status_code == 200
    assert r_dl_unicode.content == txt_bytes
    assert r_dl_unicode.headers["x-content-type-options"] == "nosniff"
    assert "text/plain" in r_dl_unicode.headers["content-type"]
    assert f"filename*=UTF-8''{quote(unicode_name, safe='')}" in r_dl_unicode.headers["content-disposition"]
    assert orm_txt.stored_filename not in r_dl_unicode.headers["content-disposition"]


def test_attachment_api_auth_rbac_isolation_and_internal_download_denial(
    api_client: TestClient,
    db_session: Session,
) -> None:
    """Verify 401 unauthenticated, cross-company Customer, unassigned Agent, and internal denial."""
    fx = _seed_actors_and_tickets(db_session)
    tid_a = fx["ticket_a"].id

    priv_cmt = comment_service.add_comment(
        db_session,
        tid_a,
        TicketCommentCreateRequest(body="Internal only note", is_internal=True),
        acting_user=fx["agent_assigned"],
    )

    # Create one public and one internal attachment on Ticket A
    r_pub = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("public.txt", b"public text", "text/plain")},
    )
    assert r_pub.status_code == 201
    pub_id = r_pub.json()["id"]

    r_priv = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        data={"comment_id": str(priv_cmt.id)},
        files={"file": ("private.log", b"private log line", "text/plain")},
    )
    assert r_priv.status_code == 201
    priv_id = r_priv.json()["id"]

    # Missing authentication -> 401 on all 3 endpoints
    assert (
        api_client.post(
            f"/api/v1/tickets/{tid_a}/attachments",
            files={"file": ("noauth.txt", b"x", "text/plain")},
        ).status_code
        == 401
    )
    assert api_client.get(f"/api/v1/tickets/{tid_a}/attachments").status_code == 401
    assert api_client.get(f"/api/v1/attachments/{pub_id}/download").status_code == 401

    # Customer cannot attach to internal comment or download internal-comment attachment -> 403
    r_cust_priv_up = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        data={"comment_id": str(priv_cmt.id)},
        files={"file": ("sneaky.txt", b"attempt", "text/plain")},
    )
    assert r_cust_priv_up.status_code == 403
    assert r_cust_priv_up.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    r_cust_priv_dl = api_client.get(
        f"/api/v1/attachments/{priv_id}/download",
        headers=_auth_header(fx["cust_a"]),
    )
    assert r_cust_priv_dl.status_code == 403
    assert r_cust_priv_dl.json()["error"]["code"] == "INSUFFICIENT_PERMISSIONS"

    # Cross-company Customer B and unassigned Support Agent denied on all 3 endpoints -> 403
    for intruder in (fx["cust_b"], fx["agent_unassigned"]):
        r_up = api_client.post(
            f"/api/v1/tickets/{tid_a}/attachments",
            headers=_auth_header(intruder),
            files={"file": ("intrude.txt", b"blocked", "text/plain")},
        )
        assert r_up.status_code == 403
        assert (
            api_client.get(
                f"/api/v1/tickets/{tid_a}/attachments",
                headers=_auth_header(intruder),
            ).status_code
            == 403
        )
        assert (
            api_client.get(
                f"/api/v1/attachments/{pub_id}/download",
                headers=_auth_header(intruder),
            ).status_code
            == 403
        )


def test_attachment_api_validation_lifecycle_comment_errors_and_missing_files(
    api_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    upload_dir: Path,
) -> None:
    """Verify invalid/spoofed/empty/oversized uploads, lifecycle blocks, comment/file 404s."""
    _patch_attachment_api_settings(monkeypatch, upload_dir, max_size_bytes=512)
    fx = _seed_actors_and_tickets(db_session)
    tid_a = fx["ticket_a"].id
    tid_b = fx["ticket_b"].id

    cmt_b = comment_service.add_comment(
        db_session,
        tid_b,
        TicketCommentCreateRequest(body="Other ticket comment", is_internal=False),
        acting_user=fx["cust_b"],
    )

    # Unsupported extension (.exe) & spoofed magic bytes (.png with PE header) -> 422, no files/rows
    r_ext = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("payload.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert r_ext.status_code == 422
    assert r_ext.json()["error"]["code"] == "UNSUPPORTED_ATTACHMENT_TYPE"

    r_spoof = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("fake.png", b"<html><script>alert(1)</script></html>", "image/png")},
    )
    assert r_spoof.status_code == 422
    assert r_spoof.json()["error"]["code"] == "INVALID_ATTACHMENT_CONTENT"

    # Empty upload -> 422 EMPTY_ATTACHMENT
    r_empty = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert r_empty.status_code == 422
    assert r_empty.json()["error"]["code"] == "EMPTY_ATTACHMENT"

    # Oversized upload (>512 bytes) -> 413 ATTACHMENT_TOO_LARGE
    r_big = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("big.txt", b"a" * 513, "text/plain")},
    )
    assert r_big.status_code == 413
    assert r_big.json()["error"]["code"] == "ATTACHMENT_TOO_LARGE"

    # Comment ownership mismatch & nonexistent comment_id & invalid comment_id
    r_mismatch = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        data={"comment_id": str(cmt_b.id)},
        files={"file": ("wrong-ticket.txt", b"hello", "text/plain")},
    )
    assert r_mismatch.status_code == 422
    assert r_mismatch.json()["error"]["code"] == "COMMENT_TICKET_MISMATCH"

    r_missing_cmt = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        data={"comment_id": "99999999"},
        files={"file": ("missing-cmt.txt", b"hello", "text/plain")},
    )
    assert r_missing_cmt.status_code == 404

    r_zero_cmt = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        data={"comment_id": "0"},
        files={"file": ("bad-cmt.txt", b"hello", "text/plain")},
    )
    assert r_zero_cmt.status_code == 422
    assert r_zero_cmt.json()["error"]["code"] == "VALIDATION_ERROR"

    # Zero attachments and zero files left on disk after all failed uploads
    assert list(upload_dir.iterdir()) == []
    assert (
        db_session.scalar(
            select(func.count(TicketAttachment.id)).where(
                TicketAttachment.ticket_id == tid_a
            )
        )
        == 0
    )

    # Seed one valid attachment for missing-disk-file test, then resolve Ticket A
    r_valid = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("keep.txt", b"valid attachment payload", "text/plain")},
    )
    assert r_valid.status_code == 201
    valid_att_id = r_valid.json()["id"]

    # Nonexistent attachment download -> 404
    assert (
        api_client.get(
            "/api/v1/attachments/99999999/download",
            headers=_auth_header(fx["lead"]),
        ).status_code
        == 404
    )

    # Missing file on disk -> 404 ATTACHMENT_FILE_MISSING without leaking path/UUID
    orm_valid = ticket_attachment_repository.get_by_id(db_session, valid_att_id)
    assert orm_valid is not None
    uuid_name = orm_valid.stored_filename
    (upload_dir / uuid_name).unlink()

    r_vanished = api_client.get(
        f"/api/v1/attachments/{valid_att_id}/download",
        headers=_auth_header(fx["cust_a"]),
    )
    assert r_vanished.status_code == 404
    assert r_vanished.json()["error"]["code"] == "ATTACHMENT_FILE_MISSING"
    assert str(upload_dir) not in r_vanished.text
    assert uuid_name not in r_vanished.text

    # Resolved ticket -> Customer blocked (422 TICKET_RESOLVED_REOPEN_REQUIRED); staff allowed
    ticket_service.transition_ticket_status(
        db_session,
        tid_a,
        TicketStatusTransitionRequest(version=1, status=TicketStatus.RESOLVED),
        acting_user=fx["agent_assigned"],
    )
    r_cust_resolved = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["cust_a"]),
        files={"file": ("cust-resolved.txt", b"reopen first", "text/plain")},
    )
    assert r_cust_resolved.status_code == 422
    assert r_cust_resolved.json()["error"]["code"] == "TICKET_RESOLVED_REOPEN_REQUIRED"

    # Closed ticket (via >7 day Resolved lazy auto-close) -> blocked for all users (422 TICKET_CLOSED)
    orm_t = ticket_repository.get_by_id(db_session, tid_a, populate_existing=True)
    assert orm_t is not None
    orm_t.resolved_at = datetime.now(UTC) - timedelta(days=8)
    db_session.commit()

    r_closed = api_client.post(
        f"/api/v1/tickets/{tid_a}/attachments",
        headers=_auth_header(fx["lead"]),
        files={"file": ("closed.txt", b"too late", "text/plain")},
    )
    assert r_closed.status_code == 422
    assert r_closed.json()["error"]["code"] == "TICKET_CLOSED"


def test_attachment_api_openapi_documents_routes_and_bearer_auth(
    api_client: TestClient,
) -> None:
    """Verify OpenAPI documents all three Stage 4.5 attachment routes with Bearer auth."""
    res = api_client.get("/openapi.json")
    assert res.status_code == 200
    paths = res.json()["paths"]

    expected = {
        "/api/v1/tickets/{ticket_id}/attachments": {"post", "get"},
        "/api/v1/attachments/{attachment_id}/download": {"get"},
    }
    for path, methods in expected.items():
        assert path in paths
        assert methods.issubset(set(paths[path].keys()))
        for method in methods:
            assert paths[path][method].get("security")
