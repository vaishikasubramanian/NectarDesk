"""Pydantic v2 request and response schemas for NectarDesk backend."""

from app.schemas.attachment import (
    AttachmentResponse,
    AttachmentUploaderSummary,
    AttachmentUploadMetadata,
)
from app.schemas.auth import (
    AuthTokenResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    RegisterCustomerRequest,
    ResetPasswordRequest,
    ResetPasswordResponse,
    ResetTokenValidateRequest,
    ResetTokenValidateResponse,
    UserResponse,
)
from app.schemas.comment import (
    CommentAuthorSummary,
    CustomerCommentCreateRequest,
    PublicCommentResponse,
    TicketCommentCreateRequest,
    TicketCommentResponse,
)
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.company import (
    CompanyCreateRequest,
    CompanyResponse,
    CompanyUpdateRequest,
)
from app.schemas.contact import (
    ContactCreateRequest,
    ContactResponse,
    ContactUpdateRequest,
)
from app.schemas.invitation import (
    InvitationCreatedResponse,
    InvitationCreateRequest,
    InvitationResponse,
)
from app.schemas.notification import (
    NotificationMarkAllReadResponse,
    NotificationResponse,
    NotificationUnreadCountResponse,
)
from app.schemas.sla import SlaPolicyResponse, SlaPolicyUpdateRequest
from app.schemas.ticket import (
    CustomerTicketCreateRequest,
    TicketAssignmentResponse,
    TicketAssignRequest,
    TicketCompanySummary,
    TicketContactSummary,
    TicketCreateRequest,
    TicketCustomerDetailResponse,
    TicketReopenRequest,
    TicketSlaPauseResponse,
    TicketStaffContactSummary,
    TicketStaffDetailResponse,
    TicketStaffSummaryResponse,
    TicketStatusHistoryResponse,
    TicketStatusTransitionRequest,
    TicketSummaryResponse,
    TicketUpdateRequest,
    TicketUserSummary,
)
from app.schemas.user import (
    AgentAvailabilityUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)

__all__ = [
    "AgentAvailabilityUpdateRequest",
    "AttachmentResponse",
    "AttachmentUploadMetadata",
    "AttachmentUploaderSummary",
    "AuthTokenResponse",
    "CommentAuthorSummary",
    "CompanyCreateRequest",
    "CompanyResponse",
    "CompanyUpdateRequest",
    "ContactCreateRequest",
    "ContactResponse",
    "ContactUpdateRequest",
    "CustomerCommentCreateRequest",
    "CustomerTicketCreateRequest",
    "ForgotPasswordRequest",
    "ForgotPasswordResponse",
    "InvitationCreateRequest",
    "InvitationCreatedResponse",
    "InvitationResponse",
    "LoginRequest",
    "NotificationMarkAllReadResponse",
    "NotificationResponse",
    "NotificationUnreadCountResponse",
    "PaginatedResponse",
    "PaginationParams",
    "PublicCommentResponse",
    "RegisterCustomerRequest",
    "ResetPasswordRequest",
    "ResetPasswordResponse",
    "ResetTokenValidateRequest",
    "ResetTokenValidateResponse",
    "SlaPolicyResponse",
    "SlaPolicyUpdateRequest",
    "TicketAssignRequest",
    "TicketAssignmentResponse",
    "TicketCommentCreateRequest",
    "TicketCommentResponse",
    "TicketCompanySummary",
    "TicketContactSummary",
    "TicketCreateRequest",
    "TicketCustomerDetailResponse",
    "TicketReopenRequest",
    "TicketSlaPauseResponse",
    "TicketStaffContactSummary",
    "TicketStaffDetailResponse",
    "TicketStaffSummaryResponse",
    "TicketStatusHistoryResponse",
    "TicketStatusTransitionRequest",
    "TicketSummaryResponse",
    "TicketUpdateRequest",
    "TicketUserSummary",
    "UserCreateRequest",
    "UserResponse",
    "UserUpdateRequest",
]
