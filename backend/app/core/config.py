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

    # Password reset, rate limiting, and email configuration (Mailpit in dev, SMTP in prod)
    FRONTEND_BASE_URL: str = "http://localhost:5173"
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30
    PASSWORD_RESET_RATE_LIMIT_REQUESTS: int = 5
    PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS: int = 900
    EMAIL_BACKEND: str = "smtp"
    EMAIL_FROM_ADDRESS: str = "noreply@nectardesk.local"
    EMAIL_FROM_NAME: str = "NectarDesk Support"
    SMTP_HOST: str = "127.0.0.1"
    SMTP_PORT: int = 1025
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_USE_TLS: bool = False
    SMTP_USE_SSL: bool = False
    SMTP_TIMEOUT_SECONDS: int = 10

    @field_validator(
        "BACKGROUND_SWEEP_INTERVAL_SECONDS",
        "PASSWORD_RESET_TOKEN_EXPIRE_MINUTES",
        "PASSWORD_RESET_RATE_LIMIT_REQUESTS",
        "PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS",
        "SMTP_PORT",
        "SMTP_TIMEOUT_SECONDS",
        mode="before",
    )
    @classmethod
    def _reject_boolean_numeric_settings(cls, value: object, info: object) -> object:
        """Reject boolean values for positive integer settings."""
        if isinstance(value, bool):
            field_name = getattr(info, "field_name", "Setting")
            raise ValueError(f"{field_name} must be a positive integer.")
        return value

    @field_validator(
        "BACKGROUND_SWEEP_INTERVAL_SECONDS",
        "PASSWORD_RESET_TOKEN_EXPIRE_MINUTES",
        "PASSWORD_RESET_RATE_LIMIT_REQUESTS",
        "PASSWORD_RESET_RATE_LIMIT_WINDOW_SECONDS",
        "SMTP_TIMEOUT_SECONDS",
    )
    @classmethod
    def _validate_positive_int_settings(cls, value: int, info: object) -> int:
        if value <= 0:
            field_name = getattr(info, "field_name", "Setting")
            raise ValueError(f"{field_name} must be greater than zero.")
        return value

    @field_validator("SMTP_PORT")
    @classmethod
    def _validate_smtp_port(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("SMTP_PORT must be between 1 and 65535.")
        return value

    @field_validator("EMAIL_BACKEND")
    @classmethod
    def _validate_email_backend(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"smtp", "console", "disabled"}:
            raise ValueError("EMAIL_BACKEND must be 'smtp', 'console', or 'disabled'.")
        return normalized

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
        if self.PASSWORD_RESET_TOKEN_EXPIRE_MINUTES <= 0:
            raise ValueError("PASSWORD_RESET_TOKEN_EXPIRE_MINUTES must be a positive integer.")
        if self.SMTP_USE_TLS and self.SMTP_USE_SSL:
            raise ValueError("SMTP_USE_TLS and SMTP_USE_SSL cannot both be enabled.")
        if not self.FRONTEND_BASE_URL.strip().startswith(("http://", "https://")):
            raise ValueError("FRONTEND_BASE_URL must start with http:// or https://.")
        if self.APP_ENV.strip().lower() == "production" and self.EMAIL_BACKEND == "console":
            raise ValueError("EMAIL_BACKEND='console' is not permitted in production.")


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
