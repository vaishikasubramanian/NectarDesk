"""SQLAlchemy 2 data-access repositories for NectarDesk backend."""

from app.repositories import (
    company_repository,
    contact_repository,
    dashboard_repository,
    invitation_repository,
    notification_repository,
    password_reset_repository,
    round_robin_repository,
    sla_policy_repository,
    ticket_assignment_repository,
    ticket_attachment_repository,
    ticket_comment_repository,
    ticket_repository,
    ticket_sla_pause_repository,
    ticket_status_history_repository,
    user_repository,
)

__all__ = [
    "company_repository",
    "contact_repository",
    "dashboard_repository",
    "invitation_repository",
    "notification_repository",
    "password_reset_repository",
    "round_robin_repository",
    "sla_policy_repository",
    "ticket_assignment_repository",
    "ticket_attachment_repository",
    "ticket_comment_repository",
    "ticket_repository",
    "ticket_sla_pause_repository",
    "ticket_status_history_repository",
    "user_repository",
]
