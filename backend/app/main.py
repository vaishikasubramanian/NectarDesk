"""FastAPI application initialization, lifespan security checks, and API routing."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI

from app.api.routes import attachments_router, auth_router, tickets_router
from app.api.routes.companies import router as companies_router
from app.api.routes.contacts import router as contacts_router
from app.api.routes.invitations import router as invitations_router
from app.api.routes.users import router as users_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Configure logging, validate security settings on startup, and log shutdown."""
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    settings.validate_security_settings()
    logger.info("Starting %s in %s mode", settings.APP_NAME, settings.APP_ENV)
    yield
    logger.info("Shutting down %s", settings.APP_NAME)


def create_app() -> FastAPI:
    """Instantiate FastAPI lazily without requiring an active PostgreSQL connection."""
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
    )
    register_exception_handlers(application)
    application.include_router(auth_router, prefix="/api/v1")
    application.include_router(companies_router, prefix="/api/v1")
    application.include_router(contacts_router, prefix="/api/v1")
    application.include_router(users_router, prefix="/api/v1")
    application.include_router(invitations_router, prefix="/api/v1")
    application.include_router(tickets_router, prefix="/api/v1")
    application.include_router(attachments_router, prefix="/api/v1")
    return application


app = create_app()
