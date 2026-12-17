"""Environment-driven SMTP (Mailpit dev / TLS SMTP prod) email delivery service."""

from __future__ import annotations

from email.message import EmailMessage
from html import escape
import logging
import smtplib
import ssl
from urllib.parse import quote

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(RuntimeError):
    """Raised when outbound email delivery fails without exposing secrets or tokens."""


def build_password_reset_link(raw_token: str) -> str:
    """Build the frontend reset link from server-configured FRONTEND_BASE_URL only."""
    settings = get_settings()
    base_url = settings.FRONTEND_BASE_URL.strip().rstrip("/")
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("FRONTEND_BASE_URL must start with http:// or https://.")
    encoded_token = quote(raw_token.strip(), safe="")
    return f"{base_url}/reset-password?token={encoded_token}"


def _build_reset_email_message(
    *,
    to_email: str,
    from_name: str,
    from_address: str,
    reset_link: str,
    expire_minutes: int,
) -> EmailMessage:
    """Construct a plain-text and HTML password reset EmailMessage."""
    message = EmailMessage()
    message["Subject"] = "NectarDesk Password Reset Request"
    message["From"] = f"{from_name} <{from_address}>"
    message["To"] = to_email

    plain_body = (
        "We received a request to reset your NectarDesk account password.\n\n"
        f"Use this single-use link within {expire_minutes} minutes to choose a new password:\n"
        f"{reset_link}\n\n"
        "If you did not request a password reset, you can safely ignore this email."
    )
    safe_link = escape(reset_link, quote=True)
    html_body = (
        "<html><body>"
        "<p>We received a request to reset your NectarDesk account password.</p>"
        f"<p>Use this single-use link within <strong>{expire_minutes} minutes</strong> "
        "to choose a new password:</p>"
        f'<p><a href="{safe_link}">Reset your NectarDesk password</a></p>'
        "<p>If you did not request a password reset, you can safely ignore this email.</p>"
        "</body></html>"
    )
    message.set_content(plain_body)
    message.add_alternative(html_body, subtype="html")
    return message


def send_password_reset_email(
    *,
    to_email: str,
    reset_link: str,
    expire_minutes: int,
) -> None:
    """Send a password reset link using Mailpit (dev) or configured SMTP (prod)."""
    settings = get_settings()
    backend = settings.EMAIL_BACKEND.strip().lower()

    if backend == "disabled":
        logger.debug("Password reset email skipped because EMAIL_BACKEND=disabled.")
        return

    if backend == "console":
        if settings.APP_ENV.strip().lower() == "production":
            raise EmailDeliveryError("Console email backend is disabled in production.")
        # Never log raw tokens or reset links containing tokens
        logger.info("Simulated password reset email dispatch in console backend.")
        return

    if backend != "smtp":
        raise EmailDeliveryError("Unsupported EMAIL_BACKEND configuration.")

    if settings.SMTP_USE_TLS and settings.SMTP_USE_SSL:
        raise EmailDeliveryError("SMTP_USE_TLS and SMTP_USE_SSL cannot both be enabled.")

    message = _build_reset_email_message(
        to_email=to_email,
        from_name=settings.EMAIL_FROM_NAME,
        from_address=settings.EMAIL_FROM_ADDRESS,
        reset_link=reset_link,
        expire_minutes=expire_minutes,
    )

    try:
        if settings.SMTP_USE_SSL:
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
                context=context,
            ) as client:
                if settings.SMTP_USERNAME:
                    client.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
                client.send_message(message)
        else:
            with smtplib.SMTP(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
            ) as client:
                client.ehlo()
                if settings.SMTP_USE_TLS:
                    client.starttls(context=ssl.create_default_context())
                    client.ehlo()
                if settings.SMTP_USERNAME:
                    client.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD or "")
                client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("SMTP password reset delivery failed (%s)", type(exc).__name__)
        raise EmailDeliveryError(
            f"Outbound email delivery failed ({type(exc).__name__})."
        ) from exc
