"""In-app notification dispatch helpers using PostgreSQL deduplication."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.enums import NotificationEventType, UserRole
from app.models.ticket import Ticket
from app.models.user import User
from app.repositories import (
    contact_repository,
    notification_repository,
    user_repository,
)
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.notification import (
    NotificationMarkAllReadResponse,
    NotificationResponse,
    NotificationUnreadCountResponse,
)

_SLA_BREACH_EVENT_TYPES = frozenset(
    {
        NotificationEventType.SLA_FIRST_RESPONSE_BREACH,
        NotificationEventType.SLA_RESOLUTION_BREACH,
    }
)


def _utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def _require_active_user(acting_user: User) -> None:
    """Reject inactive users before reading or modifying notifications."""
    if not acting_user.is_active:
        raise ForbiddenError(
            "Inactive users cannot access notifications.",
            code="INACTIVE_USER",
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


def notify_sla_breach_in_tx(
    db: Session,
    ticket: Ticket,
    *,
    event_type: NotificationEventType | str,
    now: datetime,
) -> list[int]:
    """Dispatch deduplicated SLA breach alerts to active Team Leads and active assigned agent."""
    normalized_event = NotificationEventType(event_type)
    if normalized_event not in _SLA_BREACH_EVENT_TYPES:
        raise ValueError(
            f"Unsupported SLA breach notification event_type: {normalized_event.value}"
        )

    recipient_ids = list(user_repository.get_active_team_lead_ids(db))
    if ticket.assigned_to_id is not None:
        assignee = user_repository.get_by_id(db, ticket.assigned_to_id)
        if (
            assignee is not None
            and assignee.is_active
            and assignee.role == UserRole.SUPPORT_AGENT.value
        ):
            recipient_ids.append(assignee.id)

    if normalized_event == NotificationEventType.SLA_FIRST_RESPONSE_BREACH:
        title = _format_title(f"First-Response SLA breached on ticket #{ticket.id}", ticket)
        message = (
            f"Ticket #{ticket.id} ({ticket.priority} priority) breached its "
            "first-response SLA deadline and was escalated."
        )
    else:
        title = _format_title(f"Resolution SLA breached on ticket #{ticket.id}", ticket)
        message = (
            f"Ticket #{ticket.id} ({ticket.priority} priority) breached its "
            "resolution SLA deadline and was escalated."
        )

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
            event_type=normalized_event,
            title=title,
            message=message,
            dedup_key=f"{normalized_event.value}:ticket:{ticket.id}:user:{recipient_id}",
            created_at=now,
        )
        if inserted:
            notified_ids.append(recipient_id)
    return notified_ids


def list_notifications(
    db: Session,
    *,
    acting_user: User,
    unread_only: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[NotificationResponse]:
    """Return paginated in-app notifications scoped to the authenticated recipient."""
    _require_active_user(acting_user)
    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = notification_repository.list_for_recipient(
        db,
        acting_user.id,
        unread_only=unread_only,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[NotificationResponse](
        items=[NotificationResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_unread_count(
    db: Session,
    *,
    acting_user: User,
) -> NotificationUnreadCountResponse:
    """Return the authenticated user's current unread notification count."""
    _require_active_user(acting_user)
    unread_count = notification_repository.count_unread(db, acting_user.id)
    return NotificationUnreadCountResponse(unread_count=unread_count)


def mark_notification_read(
    db: Session,
    notification_id: int,
    *,
    acting_user: User,
) -> NotificationResponse:
    """Mark one owned notification as read idempotently, preserving read_at consistency."""
    _require_active_user(acting_user)
    notification = notification_repository.get_by_id(db, notification_id)
    if notification is None:
        raise NotFoundError("Notification not found.")
    if notification.recipient_user_id != acting_user.id:
        raise ForbiddenError(
            "You do not have permission to access this notification.",
            code="INSUFFICIENT_PERMISSIONS",
        )

    try:
        changed = notification_repository.mark_read(
            db,
            notification,
            read_at=_utc_now(),
        )
        if changed:
            db.commit()
            db.refresh(notification)
    except Exception:
        db.rollback()
        raise

    return NotificationResponse.model_validate(notification)


def mark_all_notifications_read(
    db: Session,
    *,
    acting_user: User,
) -> NotificationMarkAllReadResponse:
    """Mark all unread notifications owned by the authenticated user as read."""
    _require_active_user(acting_user)
    try:
        marked_count = notification_repository.mark_all_read(
            db,
            recipient_user_id=acting_user.id,
            read_at=_utc_now(),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    return NotificationMarkAllReadResponse(marked_count=marked_count)
