"""Shared Pydantic v2 pagination and string-normalization schema primitives."""

from __future__ import annotations

from typing import Annotated, Any, Generic, TypeVar

from pydantic import BaseModel, BeforeValidator, Field

T = TypeVar("T")


def _strip_optional_string(value: Any) -> Any:
    """Trim optional strings and normalize blank strings to None."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return value


OptionalTrimmedStr = Annotated[str | None, BeforeValidator(_strip_optional_string)]


class PaginationParams(BaseModel):
    """Bounded offset/limit pagination parameters."""

    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class PaginatedResponse(BaseModel, Generic[T]):
    """Standardized paginated list response envelope."""

    items: list[T]
    total: int = Field(..., ge=0)
    limit: int = Field(..., ge=1, le=100)
    offset: int = Field(..., ge=0)
