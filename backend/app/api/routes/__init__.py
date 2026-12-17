"""API route modules for NectarDesk."""

from app.api.routes.ai import router as ai_router
from app.api.routes.attachments import router as attachments_router
from app.api.routes.auth import router as auth_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.health import router as health_router
from app.api.routes.notifications import router as notifications_router
from app.api.routes.sla_policies import router as sla_policies_router
from app.api.routes.tickets import router as tickets_router

__all__ = [
    "ai_router",
    "attachments_router",
    "auth_router",
    "dashboard_router",
    "health_router",
    "notifications_router",
    "sla_policies_router",
    "tickets_router",
]
