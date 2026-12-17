"""FastAPI application initialization, lifespan security checks, and API routing."""

from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI

from app.ai.service import (
    get_category_ai_service,
    get_priority_ai_service,
    get_reply_ai_service,
    get_sentiment_ai_service,
)
from app.api.routes import (
    ai_router,
    attachments_router,
    auth_router,
    dashboard_router,
    health_router,
    notifications_router,
    sla_policies_router,
    tickets_router,
)
from app.api.routes.companies import router as companies_router
from app.api.routes.contacts import router as contacts_router
from app.api.routes.invitations import router as invitations_router
from app.api.routes.users import router as users_router
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging
from app.services import scheduler_service

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Configure logging, validate security settings, and manage background scheduler lifecycle."""
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL)
    settings.validate_security_settings()
    try:
        get_category_ai_service()
    except Exception as exc:
        logger.warning(
            "AI category service startup warmup degraded safely (%s)",
            type(exc).__name__,
        )
    try:
        get_priority_ai_service()
    except Exception as exc:
        logger.warning(
            "AI priority service startup warmup degraded safely (%s)",
            type(exc).__name__,
        )
    try:
        get_sentiment_ai_service()
    except Exception as exc:
        logger.warning(
            "AI sentiment service startup warmup degraded safely (%s)",
            type(exc).__name__,
        )
    try:
        get_reply_ai_service()
    except Exception as exc:
        logger.warning(
            "AI reply suggestion service startup warmup degraded safely (%s)",
            type(exc).__name__,
        )
    app.state.scheduler = None
    scheduler = None
    if settings.ENABLE_BACKGROUND_SCHEDULER:
        scheduler = scheduler_service.start_scheduler(
            app,
            interval_seconds=settings.BACKGROUND_SWEEP_INTERVAL_SECONDS,
        )
    logger.info("Starting %s in %s mode", settings.APP_NAME, settings.APP_ENV)
    try:
        yield
    finally:
        if scheduler is not None:
            await scheduler_service.stop_scheduler(app, scheduler)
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
    application.include_router(health_router, prefix="/api/v1")
    application.include_router(companies_router, prefix="/api/v1")
    application.include_router(contacts_router, prefix="/api/v1")
    application.include_router(users_router, prefix="/api/v1")
    application.include_router(invitations_router, prefix="/api/v1")
    application.include_router(tickets_router, prefix="/api/v1")
    application.include_router(attachments_router, prefix="/api/v1")
    application.include_router(sla_policies_router, prefix="/api/v1")
    application.include_router(notifications_router, prefix="/api/v1")
    application.include_router(dashboard_router, prefix="/api/v1")
    application.include_router(ai_router, prefix="/api/v1")
    return application


app = create_app()
