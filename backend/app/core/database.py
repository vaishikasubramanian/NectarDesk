"""SQLAlchemy 2 database engine, Base metadata, session factory, and connectivity check."""

from collections.abc import Generator
import logging

from sqlalchemy import Engine, MetaData, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Preserves explicit constraint names from DATABASE_DESIGN.md while giving
# unnamed PKs, FKs, indexes, and unique constraints predictable Alembic names.
POSTGRES_NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative base class shared by all SQLAlchemy 2 ORM models."""

    metadata = MetaData(naming_convention=POSTGRES_NAMING_CONVENTION)


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy 2 engine without opening a database connection yet."""
    url = database_url or get_settings().DATABASE_URL
    return create_engine(
        url,
        pool_pre_ping=True,
        future=True,
    )


engine = create_db_engine()

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a scoped SQLAlchemy session and always close it after request completion."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database_connection(db_engine: Engine | None = None) -> bool:
    """Verify PostgreSQL connectivity by running SELECT 1.

    Returns True only if SELECT 1 executes and returns 1.
    Logs only the exception class on failure so credentials are never exposed.
    """
    target_engine = db_engine or engine
    try:
        with target_engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar_one()
            return result == 1
    except Exception as exc:
        logger.error("Database connectivity check failed (%s)", type(exc).__name__)
        return False
