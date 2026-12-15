"""FastAPI dependencies for database sessions, JWT authentication, and RBAC."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.models.enums import UserRole
from app.models.user import User
from app.services import auth_service

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Authenticate Bearer JWT and resolve the live active User from PostgreSQL."""
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials.strip()
    ):
        raise UnauthorizedError("Authentication required.", code="UNAUTHORIZED")

    return auth_service.get_authenticated_user(db, credentials.credentials)


def require_roles(*allowed_roles: UserRole) -> Callable[[User], User]:
    """Build a FastAPI dependency enforcing that the live DB user holds an allowed role."""
    if not allowed_roles:
        raise ValueError("At least one allowed role must be provided to require_roles().")

    allowed_values = frozenset(UserRole(role).value for role in allowed_roles)

    def _require_role(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_values:
            raise ForbiddenError(
                "You do not have permission to perform this action.",
                code="INSUFFICIENT_PERMISSIONS",
            )
        return current_user

    return _require_role


require_customer = require_roles(UserRole.CUSTOMER)
require_staff = require_roles(
    UserRole.SUPPORT_AGENT,
    UserRole.TEAM_LEAD,
    UserRole.ADMIN,
)
require_lead_or_admin = require_roles(UserRole.TEAM_LEAD, UserRole.ADMIN)
require_admin = require_roles(UserRole.ADMIN)
