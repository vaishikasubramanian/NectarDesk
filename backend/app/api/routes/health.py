"""Health check endpoint verifying application readiness and PostgreSQL connectivity."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, status as http_status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.schemas.health import HealthResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=HealthResponse,
    status_code=http_status.HTTP_200_OK,
    responses={
        http_status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": HealthResponse,
            "description": "Database connectivity check failed.",
        }
    },
    summary="Check API and PostgreSQL database readiness",
)
def health_check(db: Session = Depends(get_db)) -> HealthResponse | JSONResponse:
    """Execute a lightweight SELECT 1 probe and return 200 when healthy or 503 on failure."""
    try:
        probe = db.execute(text("SELECT 1")).scalar_one()
        if probe == 1:
            return HealthResponse(status="ok", database="ok")
        logger.error("Health check received unexpected SELECT 1 probe result.")
    except Exception as exc:
        logger.error("Health check database query failed (%s)", type(exc).__name__)

    return JSONResponse(
        status_code=http_status.HTTP_503_SERVICE_UNAVAILABLE,
        content=HealthResponse(status="error", database="unavailable").model_dump(),
    )
