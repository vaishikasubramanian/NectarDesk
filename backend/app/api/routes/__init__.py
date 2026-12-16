"""API route modules for NectarDesk."""

from app.api.routes.auth import router as auth_router
from app.api.routes.tickets import router as tickets_router

__all__ = ["auth_router", "tickets_router"]
