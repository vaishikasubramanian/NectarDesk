"""Pydantic response schema for service health and database readiness."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Health probe payload reporting application and database availability."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "error"]
    database: Literal["ok", "unavailable"]
