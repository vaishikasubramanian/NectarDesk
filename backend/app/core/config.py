"""Application configuration loaded from the project root .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve NectarDesk/.env regardless of whether commands run from root or backend/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Typed environment settings for NectarDesk backend."""

    APP_NAME: str = "NectarDesk"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # Required for Module 1 startup
    DATABASE_URL: str

    # Used in Stage 5 testing and Module 2 auth/invitations (not validated in Module 1)
    TEST_DATABASE_URL: str | None = None
    SECRET_KEY: str | None = None
    INVITATION_PEPPER: str | None = None
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Configurable attachment defaults (used in later modules)
    UPLOAD_DIR: str = "./backend/uploads"
    MAX_ATTACHMENT_SIZE_BYTES: int = 5_242_880

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
