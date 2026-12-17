"""HTTP integration tests for GET /api/v1/health."""

from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.main import app

TEST_SECRET_KEY = "phase1-health-api-jwt-secret-key-at-least-48-1"
TEST_INVITATION_PEPPER = "phase1-health-api-pepper-secret-at-least-48-1"
TEST_DUMMY_DB_URL = "postgresql+psycopg://u:p@127.0.0.1:5999/nectardesk_test_db"


def _patch_api_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate settings with background scheduler disabled for health tests."""
    cfg = Settings(
        _env_file=None,
        DATABASE_URL=TEST_DUMMY_DB_URL,
        TEST_DATABASE_URL=TEST_DUMMY_DB_URL,
        SECRET_KEY=TEST_SECRET_KEY,
        INVITATION_PEPPER=TEST_INVITATION_PEPPER,
        ENABLE_BACKGROUND_SCHEDULER=False,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: cfg)


@pytest.fixture()
def api_client(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[TestClient, None, None]:
    """Yield FastAPI TestClient wired to rollback-isolated nectardesk_test_db session."""
    _patch_api_settings(monkeypatch)
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def test_health_check_returns_200_when_database_is_reachable(
    api_client: TestClient,
) -> None:
    """GET /api/v1/health should succeed without auth when SELECT 1 passes."""
    response = api_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_check_returns_503_when_database_query_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/v1/health should return 503 without leaking connection details on DB failure."""
    _patch_api_settings(monkeypatch)

    class _FailingSession:
        def execute(self, *_args: object, **_kwargs: object) -> object:
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("postgresql://secret_user:secret_pass@db:5432/nectardesk_db unreachable"),
            )

    app.dependency_overrides[get_db] = lambda: _FailingSession()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable"}
    assert "secret_pass" not in response.text
    assert "secret_user" not in response.text


def test_health_check_returns_503_on_unexpected_probe_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/v1/health should return 503 if SELECT 1 returns anything other than 1."""
    _patch_api_settings(monkeypatch)

    class _UnexpectedScalar:
        def scalar_one(self) -> int:
            return 0

    class _UnexpectedSession:
        def execute(self, *_args: object, **_kwargs: object) -> _UnexpectedScalar:
            return _UnexpectedScalar()

    app.dependency_overrides[get_db] = lambda: _UnexpectedSession()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable"}


def test_openapi_documents_public_health_endpoint(api_client: TestClient) -> None:
    """OpenAPI should document /api/v1/health as a public GET endpoint."""
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/health" in paths
    health_op = paths["/api/v1/health"]["get"]
    assert not health_op.get("security")
    assert "200" in health_op["responses"]
    assert "503" in health_op["responses"]
