"""Domain enums for NectarDesk SQLAlchemy 2 models."""

from enum import StrEnum


class UserRole(StrEnum):
    """Official NectarDesk user roles."""

    CUSTOMER = "Customer"
    SUPPORT_AGENT = "Support Agent"
    TEAM_LEAD = "Team Lead"
    ADMIN = "Admin"


class TicketPriority(StrEnum):
    """Supported ticket and SLA priority levels."""

    URGENT = "Urgent"
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class TicketCategory(StrEnum):
    """Supported ticket categories."""

    TECHNICAL = "Technical"
    BILLING = "Billing"
    ACCOUNT = "Account"
    BUG = "Bug"
    FEATURE_REQUEST = "Feature Request"
    GENERAL = "General"


class TicketStatus(StrEnum):
    """Official ticket lifecycle statuses."""

    NEW = "New"
    OPEN = "Open"
    IN_PROGRESS = "In Progress"
    WAITING_ON_CUSTOMER = "Waiting on Customer"
    RESOLVED = "Resolved"
    CLOSED = "Closed"


class AiClassificationSource(StrEnum):
    """Origin of automated ticket category/priority classification."""

    ML_MODEL = "ml_model"
    FALLBACK_RULES = "fallback_rules"


class SentimentLabel(StrEnum):
    """Customer sentiment labels produced by sentiment analysis."""

    POSITIVE = "Positive"
    NEUTRAL = "Neutral"
    NEGATIVE = "Negative"
    ANGRY = "Angry"


class StatusChangeSource(StrEnum):
    """Origin of a ticket status transition."""

    USER = "user"
    SYSTEM_AUTO_ASSIGN = "system_auto_assign"
    SYSTEM_CUSTOMER_REPLY = "system_customer_reply"
    SYSTEM_AUTO_CLOSE = "system_auto_close"


class AssignmentType(StrEnum):
    """Method used to assign a ticket to a Support Agent."""

    ROUND_ROBIN = "round_robin"
    MANUAL = "manual"


class NotificationEventType(StrEnum):
    """In-app notification event categories."""

    NEW_TICKET = "new_ticket"
    TICKET_ASSIGNED = "ticket_assigned"
    TICKET_REPLY = "ticket_reply"
    SLA_FIRST_RESPONSE_BREACH = "sla_first_response_breach"
    SLA_RESOLUTION_BREACH = "sla_resolution_breach"
