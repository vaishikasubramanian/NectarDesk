"""Business services for Admin user, role, and Support Agent availability management."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import (
    BusinessRuleError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
)
from app.core.security import hash_password
from app.models.enums import UserRole
from app.models.user import User
from app.repositories import user_repository
from app.schemas.auth import UserResponse
from app.schemas.common import PaginatedResponse, PaginationParams
from app.schemas.user import (
    AgentAvailabilityUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)

_INTERNAL_STAFF_ROLES = frozenset(
    {UserRole.SUPPORT_AGENT, UserRole.TEAM_LEAD, UserRole.ADMIN}
)


def _extract_constraint_name(exc: IntegrityError) -> str | None:
    """Extract the PostgreSQL constraint/index name from a SQLAlchemy IntegrityError."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return None


def _require_active_admin(acting_admin: User) -> None:
    """Enforce Admin authorization inside the service layer as defense-in-depth."""
    if acting_admin.role != UserRole.ADMIN.value or not acting_admin.is_active:
        raise ForbiddenError(
            "Only active Administrators can manage user accounts.",
            code="INSUFFICIENT_PERMISSIONS",
        )


def create_staff_user(
    db: Session,
    payload: UserCreateRequest,
    *,
    acting_admin: User,
) -> UserResponse:
    """Create an internal staff account (Support Agent, Team Lead, or Admin) with company_id=None."""
    _require_active_admin(acting_admin)

    if payload.role not in _INTERNAL_STAFF_ROLES:
        raise BusinessRuleError(
            "Admin user creation supports only internal staff roles.",
            code="INVALID_ROLE",
        )

    if payload.role == UserRole.SUPPORT_AGENT:
        is_available = (
            False
            if payload.is_available_for_assignment is None
            else payload.is_available_for_assignment
        )
    else:
        if payload.is_available_for_assignment is True:
            raise BusinessRuleError(
                "Only Support Agent accounts can have assignment availability enabled.",
                code="INVALID_AVAILABILITY",
            )
        is_available = False

    normalized_email = payload.email.strip().lower()
    if user_repository.get_by_email_ci(db, normalized_email) is not None:
        raise ConflictError("An account with this email already exists.")

    try:
        user = user_repository.create(
            db,
            company_id=None,
            full_name=payload.full_name,
            email=normalized_email,
            password_hash=hash_password(payload.password),
            role=payload.role,
            is_active=payload.is_active,
            is_available_for_assignment=is_available,
        )
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        if _extract_constraint_name(exc) == "uq_users_email_lower":
            raise ConflictError("An account with this email already exists.") from exc
        raise
    except Exception:
        db.rollback()
        raise

    return UserResponse.model_validate(user)


def list_users(
    db: Session,
    *,
    acting_admin: User,
    role: UserRole | None = None,
    is_active: bool | None = None,
    is_available_for_assignment: bool | None = None,
    company_id: int | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PaginatedResponse[UserResponse]:
    """List paginated users matching optional directory filters."""
    _require_active_admin(acting_admin)
    pagination = PaginationParams(limit=limit, offset=offset)
    items, total = user_repository.list_filtered(
        db,
        role=role,
        is_active=is_active,
        is_available_for_assignment=is_available_for_assignment,
        company_id=company_id,
        search=search,
        limit=pagination.limit,
        offset=pagination.offset,
    )
    return PaginatedResponse[UserResponse](
        items=[UserResponse.model_validate(item) for item in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


def get_user(
    db: Session,
    user_id: int,
    *,
    acting_admin: User,
) -> UserResponse:
    """Retrieve a user record by ID or raise 404 NotFoundError."""
    _require_active_admin(acting_admin)
    user = user_repository.get_by_id(db, user_id)
    if user is None:
        raise NotFoundError("User not found.")
    return UserResponse.model_validate(user)


def update_user(
    db: Session,
    *,
    target_user_id: int,
    payload: UserUpdateRequest,
    acting_admin: User,
) -> UserResponse:
    """Update a user atomically with self-protection, role-boundary, and last-Admin locks."""
    _require_active_admin(acting_admin)

    if target_user_id == acting_admin.id:
        if "is_active" in payload.model_fields_set and payload.is_active is False:
            raise BusinessRuleError(
                "Administrators cannot deactivate their own account.",
                code="SELF_DEACTIVATION_FORBIDDEN",
            )
        if (
            "role" in payload.model_fields_set
            and payload.role is not None
            and payload.role != UserRole.ADMIN
        ):
            raise BusinessRuleError(
                "Administrators cannot demote their own role.",
                code="SELF_DEMOTION_FORBIDDEN",
            )

    touches_admin_membership = (
        "role" in payload.model_fields_set
        or "is_active" in payload.model_fields_set
    )

    # Lock active Admin rows in ascending ID order BEFORE locking target_user to prevent deadlocks
    active_admin_ids: list[int] = []
    if touches_admin_membership:
        active_admin_ids = user_repository.get_active_admin_ids_for_update(db)

    target_user = user_repository.get_by_id_for_update(db, target_user_id)
    if target_user is None:
        db.rollback()
        raise NotFoundError("User not found.")

    current_role = UserRole(target_user.role)
    next_role = (
        payload.role
        if ("role" in payload.model_fields_set and payload.role is not None)
        else current_role
    )

    if current_role == UserRole.CUSTOMER and next_role != UserRole.CUSTOMER:
        db.rollback()
        raise BusinessRuleError(
            "Customer accounts cannot be converted to internal staff roles.",
            code="INVALID_ROLE_TRANSITION",
        )
    if current_role != UserRole.CUSTOMER and next_role == UserRole.CUSTOMER:
        db.rollback()
        raise BusinessRuleError(
            "Internal staff accounts cannot be converted to Customer accounts.",
            code="INVALID_ROLE_TRANSITION",
        )

    next_is_active = (
        payload.is_active
        if ("is_active" in payload.model_fields_set and payload.is_active is not None)
        else target_user.is_active
    )

    was_active_admin = current_role == UserRole.ADMIN and target_user.is_active
    remains_active_admin = next_role == UserRole.ADMIN and next_is_active
    if was_active_admin and not remains_active_admin:
        remaining_admins = [
            admin_id for admin_id in active_admin_ids if admin_id != target_user.id
        ]
        if not remaining_admins:
            db.rollback()
            raise BusinessRuleError(
                "Cannot deactivate or demote the last active Admin.",
                code="LAST_ADMIN_PROTECTED",
            )

    if "is_available_for_assignment" in payload.model_fields_set:
        if (
            payload.is_available_for_assignment is True
            and next_role != UserRole.SUPPORT_AGENT
        ):
            db.rollback()
            raise BusinessRuleError(
                "Only Support Agent accounts can have assignment availability enabled.",
                code="INVALID_AVAILABILITY",
            )

    try:
        if "full_name" in payload.model_fields_set and payload.full_name is not None:
            target_user.full_name = payload.full_name
        target_user.role = next_role.value
        target_user.is_active = next_is_active

        if "is_available_for_assignment" in payload.model_fields_set:
            target_user.is_available_for_assignment = bool(
                payload.is_available_for_assignment
            )
        elif (
            "role" in payload.model_fields_set
            and next_role != UserRole.SUPPORT_AGENT
        ):
            target_user.is_available_for_assignment = False

        db.commit()
        db.refresh(target_user)
    except Exception:
        db.rollback()
        raise

    return UserResponse.model_validate(target_user)


def update_agent_availability(
    db: Session,
    *,
    target_user_id: int,
    payload: AgentAvailabilityUpdateRequest,
    acting_admin: User,
) -> UserResponse:
    """Toggle round-robin assignment availability for a Support Agent user."""
    _require_active_admin(acting_admin)

    target_user = user_repository.get_by_id_for_update(db, target_user_id)
    if target_user is None:
        db.rollback()
        raise NotFoundError("User not found.")

    if target_user.role != UserRole.SUPPORT_AGENT.value:
        db.rollback()
        raise BusinessRuleError(
            "Only Support Agent accounts can have assignment availability updated.",
            code="INVALID_AVAILABILITY",
        )

    try:
        target_user.is_available_for_assignment = payload.is_available_for_assignment
        db.commit()
        db.refresh(target_user)
    except Exception:
        db.rollback()
        raise

    return UserResponse.model_validate(target_user)
