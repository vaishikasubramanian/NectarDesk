"""Domain/API exceptions and uniform JSON error response builders."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base application error translated into NectarDesk's uniform JSON error envelope."""

    default_status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_code: str = "INTERNAL_ERROR"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.status_code = status_code or self.default_status_code
        self.details = details
        self.headers = headers


class BadRequestError(AppError):
    """Raised when a client request violates input or invitation preconditions (HTTP 400)."""

    default_status_code = status.HTTP_400_BAD_REQUEST
    default_code = "BAD_REQUEST"


class UnauthorizedError(AppError):
    """Raised when authentication credentials or JWT tokens are missing or invalid (HTTP 401)."""

    default_status_code = status.HTTP_401_UNAUTHORIZED
    default_code = "UNAUTHORIZED"

    def __init__(
        self,
        message: str = "Authentication required.",
        *,
        code: str | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            details=details,
            headers={"WWW-Authenticate": "Bearer"},
        )


class ForbiddenError(AppError):
    """Raised when an authenticated user lacks permission for a resource or action (HTTP 403)."""

    default_status_code = status.HTTP_403_FORBIDDEN
    default_code = "FORBIDDEN"


class NotFoundError(AppError):
    """Raised when a requested resource does not exist (HTTP 404)."""

    default_status_code = status.HTTP_404_NOT_FOUND
    default_code = "NOT_FOUND"


class ConflictError(AppError):
    """Raised on uniqueness violations or optimistic concurrency conflicts (HTTP 409)."""

    default_status_code = status.HTTP_409_CONFLICT
    default_code = "CONFLICT"


class PayloadTooLargeError(AppError):
    """Raised when an uploaded file exceeds configured size limits (HTTP 413)."""

    default_status_code = status.HTTP_413_CONTENT_TOO_LARGE
    default_code = "PAYLOAD_TOO_LARGE"


class BusinessRuleError(AppError):
    """Raised when a domain workflow rule or state transition is invalid (HTTP 422)."""

    default_status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    default_code = "BUSINESS_RULE_VIOLATION"


class RateLimitError(AppError):
    """Raised when a caller exceeds an endpoint's rate limit (HTTP 429)."""

    default_status_code = status.HTTP_429_TOO_MANY_REQUESTS
    default_code = "RATE_LIMIT_EXCEEDED"

    def __init__(
        self,
        message: str = "Too many requests. Please try again later.",
        *,
        code: str | None = None,
        retry_after_seconds: int | None = None,
        details: Any = None,
    ) -> None:
        headers = (
            {"Retry-After": str(retry_after_seconds)}
            if retry_after_seconds is not None and retry_after_seconds > 0
            else None
        )
        super().__init__(
            message,
            code=code,
            details=details,
            headers=headers,
        )


def build_error_payload(
    *,
    code: str,
    message: str,
    details: Any = None,
) -> dict[str, Any]:
    """Build the standardized JSON error envelope defined in ARCHITECTURE.md."""
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details,
        }
    }


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    """Serialize domain AppError instances into the uniform JSON error envelope."""
    return JSONResponse(
        status_code=exc.status_code,
        content=build_error_payload(
            code=exc.code,
            message=exc.message,
            details=exc.details,
        ),
        headers=exc.headers,
    )


async def validation_error_handler(
    _request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Serialize FastAPI/Pydantic validation errors into the uniform JSON error envelope."""
    sanitized_errors = [
        {
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "Invalid input.")),
            "type": str(err.get("type", "value_error")),
        }
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=build_error_payload(
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            details=sanitized_errors,
        ),
    )


async def unhandled_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """Log unexpected server failures safely and return a generic HTTP 500 envelope."""
    logger.error("Unhandled server exception (%s)", type(exc).__name__)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=build_error_payload(
            code="INTERNAL_ERROR",
            message="An unexpected internal server error occurred.",
            details=None,
        ),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on a FastAPI application instance."""
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
