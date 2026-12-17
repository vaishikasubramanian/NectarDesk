"""SQLAlchemy 2 ORM models package (all 13 NectarDesk tables)."""

from app.core.database import Base
from app.models.company import Company
from app.models.company_invitation import CompanyInvitation
from app.models.contact import Contact
from app.models.enums import (
    AiClassificationSource,
    AssignmentType,
    NotificationEventType,
    SentimentLabel,
    StatusChangeSource,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    UserRole,
)
from app.models.notification import Notification
from app.models.password_reset_token import PasswordResetToken
from app.models.round_robin_state import RoundRobinState
from app.models.sla_policy import SlaPolicy
from app.models.ticket import Ticket
from app.models.ticket_assignment import TicketAssignment
from app.models.ticket_attachment import TicketAttachment
from app.models.ticket_comment import TicketComment
from app.models.ticket_sla_pause import TicketSlaPause
from app.models.ticket_status_history import TicketStatusHistory
from app.models.user import User

__all__ = [
    "Base",
    "UserRole",
    "TicketPriority",
    "TicketCategory",
    "TicketStatus",
    "AiClassificationSource",
    "SentimentLabel",
    "StatusChangeSource",
    "AssignmentType",
    "NotificationEventType",
    "Company",
    "User",
    "Contact",
    "CompanyInvitation",
    "SlaPolicy",
    "RoundRobinState",
    "Ticket",
    "TicketSlaPause",
    "TicketComment",
    "TicketAttachment",
    "TicketStatusHistory",
    "TicketAssignment",
    "Notification",
    "PasswordResetToken",
]
