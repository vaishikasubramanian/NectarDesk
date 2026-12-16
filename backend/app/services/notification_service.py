"""In-app notification dispatch helpers using PostgreSQL deduplication."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.models.enums import NotificationEventType, UserRole
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import (
    contact_repository,
    notification_repository,
    user_repository,
)


def _format_title(prefix: str, ticket: Ticket) -> str:
    """Build a notification title bounded safely within Notification.title VARCHAR(200)."""
    return f"{prefix}: {ticket.title}"[:200]


def notify_new_ticket_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    now: datetime,
) -> list[int]:
    """Notify all active Team Leads when a new ticket is created (flush only)."""
    notified_ids: list[int] = []
    title = _format_title(f"New ticket #{ticket.id}", ticket)
    message = f"A new {ticket.priority} priority ticket (#{ticket.id}) was submitted."

    for lead_id in user_repository.get_active_team_lead_ids(db):
        inserted = notification_repository.create_deduplicated(
            db,
            recipient_user_id=lead_id,
            ticket_id=ticket.id,
            event_type=NotificationEventType.NEW_TICKET,
            title=title,
            message=message,
            dedup_key=f"new_ticket:ticket:{ticket.id}:user:{lead_id}",
            created_at=now,
        )
        if inserted:
            notified_ids.append(lead_id)
    return notified_ids


def notify_ticket_assigned_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    assignee_id: int,
    assignment_id: int,
    now: datetime,
) -> bool:
    """Notify the assigned Support Agent for a specific assignment event (flush only)."""
    return notification_repository.create_deduplicated(
        db,
        recipient_user_id=assignee_id,
        ticket_id=ticket.id,
        event_type=NotificationEventType.TICKET_ASSIGNED,
        title=_format_title(f"Assigned to ticket #{ticket.id}", ticket),
        message=(
            f"Ticket #{ticket.id} ({ticket.priority} priority) has been assigned to you."
        ),
        dedup_key=(
            f"ticket_assigned:ticket:{ticket.id}:assignment:{assignment_id}"
            f":user:{assignee_id}"
        ),
        created_at=now,
    )


def notify_ticket_reply_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    author: User,
    comment_id: int,
    now: datetime,
) -> list[int]:
    """Notify the appropriate counterparty on a public ticket reply (flush only).

    - Customer reply -> active assigned Support Agent, or active Team Leads when unassigned
      (or if the assigned agent is inactive).
    - Staff public reply -> active Customer user linked to the ticket's Contact.
    """
    recipient_ids: list[int] = []
    if author.role == UserRole.CUSTOMER.value:
        if ticket.assigned_to_id is not None:
            assignee = user_repository.get_by_id(db, ticket.assigned_to_id)
            if assignee is not None and assignee.is_active:
                recipient_ids.append(assignee.id)
        if not recipient_ids:
            recipient_ids.extend(user_repository.get_active_team_lead_ids(db))
    else:
        contact = ticket.contact or contact_repository.get_by_id(db, ticket.contact_id)
        if contact is not None and contact.user_id is not None:
            customer_user = user_repository.get_by_id(db, contact.user_id)
            if (
                customer_user is not None
                and customer_user.is_active
                and customer_user.id != author.id
            ):
                recipient_ids.append(customer_user.id)

    title = _format_title(f"New reply on ticket #{ticket.id}", ticket)
    message = f"{author.full_name} replied on ticket #{ticket.id}."
    notified_ids: list[int] = []
    seen: set[int] = set()
    for recipient_id in recipient_ids:
        if recipient_id in seen:
            continue
        seen.add(recipient_id)
        inserted = notification_repository.create_deduplicated(
            db,
            recipient_user_id=recipient_id,
            ticket_id=ticket.id,
            event_type=NotificationEventType.TICKET_REPLY,
            title=title,
            message=message,
            dedup_key=(
                f"ticket_reply:ticket:{ticket.id}:comment:{comment_id}"
                f":user:{recipient_id}"
            ),
            created_at=now,
        )
        if inserted:
            notified_ids.append(recipient_id)
    return notified_ids
