"""Pydantic v2 request and response schemas for NectarDesk backend."""

from app.schemas.auth import (
    AuthTokenResponse,
    LoginRequest,
    RegisterCustomerRequest,
    UserResponse,
)
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.company import (
    CompanyCreateRequest,
    CompanyResponse,
    CompanyUpdateRequest,
)
from app.schemas.invitation import (
    InvitationCreatedResponse,
    InvitationCreateRequest,
    InvitationResponse,
)
from app.schemas.user import (
    AgentAvailabilityUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)

__all__ = [
    "AgentAvailabilityUpdateRequest",
    "AuthTokenResponse",
    "CompanyCreateRequest",
    "CompanyResponse",
    "CompanyUpdateRequest",
    "InvitationCreateRequest",
    "InvitationCreatedResponse",
    "InvitationResponse",
    "LoginRequest",
    "PaginatedResponse",
    "PaginationParams",
    "RegisterCustomerRequest",
    "UserCreateRequest",
    "UserResponse",
    "UserUpdateRequest",
]
