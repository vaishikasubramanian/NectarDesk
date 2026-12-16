"""Application configuration loaded from the project root .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve NectarDesk/.env regardless of whether commands run from root or backend/
PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"
MIN_SECRET_LENGTH = 32


def _validate_secret_value(value: str | None, env_name: str) -> str:
    """Validate that a required security secret is non-placeholder and sufficiently long."""
    if value is None or not value.strip():
        raise ValueError(f"{env_name} must be configured and non-empty.")

    normalized = value.strip()
    if "CHANGE_ME" in normalized.upper():
        raise ValueError(f"{env_name} must not use a CHANGE_ME placeholder value.")

    if len(normalized) < MIN_SECRET_LENGTH:
        raise ValueError(
            f"{env_name} must be at least {MIN_SECRET_LENGTH} characters long."
        )

    return normalized


class Settings(BaseSettings):
    """Typed environment settings for NectarDesk backend."""

    APP_NAME: str = "NectarDesk"
    APP_ENV: str = "development"
    LOG_LEVEL: str = "INFO"

    # Required for Module 1 startup
    DATABASE_URL: str

    # Security and testing configuration (validated on demand without fallback secrets)
    TEST_DATABASE_URL: str | None = None
    SECRET_KEY: str | None = None
    INVITATION_PEPPER: str | None = None
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60

    # Configurable attachment defaults (used in later modules)
    UPLOAD_DIR: str = "./backend/uploads"
    MAX_ATTACHMENT_SIZE_BYTES: int = 5_242_880

    # Background scheduler configuration
    BACKGROUND_SWEEP_INTERVAL_SECONDS: int = 60
    ENABLE_BACKGROUND_SCHEDULER: bool = True

    @field_validator("BACKGROUND_SWEEP_INTERVAL_SECONDS", mode="before")
    @classmethod
    def _validate_sweep_interval(cls, value: object) -> object:
        """Reject boolean values and require strictly positive sweep intervals."""
        if isinstance(value, bool):
            raise ValueError("BACKGROUND_SWEEP_INTERVAL_SECONDS must be a positive integer.")
        return value

    @field_validator("BACKGROUND_SWEEP_INTERVAL_SECONDS")
    @classmethod
    def _validate_positive_sweep_interval(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("BACKGROUND_SWEEP_INTERVAL_SECONDS must be greater than zero.")
        return value

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    def require_secret_key(self) -> str:
        """Return validated SECRET_KEY and verify it differs from INVITATION_PEPPER."""
        secret_key = _validate_secret_value(self.SECRET_KEY, "SECRET_KEY")
        if self.INVITATION_PEPPER is not None and self.INVITATION_PEPPER.strip():
            if secret_key == self.INVITATION_PEPPER.strip():
                raise ValueError(
                    "SECRET_KEY and INVITATION_PEPPER must be distinct values."
                )
        return secret_key

    def require_invitation_pepper(self) -> str:
        """Return validated INVITATION_PEPPER and verify it differs from SECRET_KEY."""
        pepper = _validate_secret_value(self.INVITATION_PEPPER, "INVITATION_PEPPER")
        if self.SECRET_KEY is not None and self.SECRET_KEY.strip():
            if pepper == self.SECRET_KEY.strip():
                raise ValueError(
                    "SECRET_KEY and INVITATION_PEPPER must be distinct values."
                )
        return pepper

    def validate_security_settings(self) -> None:
        """Validate all authentication and invitation security settings strictly."""
        secret_key = self.require_secret_key()
        pepper = self.require_invitation_pepper()
        if secret_key == pepper:
            raise ValueError("SECRET_KEY and INVITATION_PEPPER must be distinct values.")
        if self.ACCESS_TOKEN_EXPIRE_MINUTES <= 0:
            raise ValueError("ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer.")


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
