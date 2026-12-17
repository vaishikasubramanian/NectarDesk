"""Interactive development-only CLI utility to reset an existing user's password.

Usage (from repository root):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\reset_user_password.py
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\reset_user_password.py --email customer1@example.com
"""

from __future__ import annotations

import argparse
import getpass
from pathlib import Path
import sys

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import text

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.repositories import user_repository  # noqa: E402
from app.schemas.auth import NormalizedEmail  # noqa: E402

EXPECTED_DEV_DATABASE = "nectardesk_db"
EXPECTED_APP_ENV = "development"
_EMAIL_ADAPTER = TypeAdapter(NormalizedEmail)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse optional CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Reset a user's password hash in the NectarDesk development database.",
    )
    parser.add_argument(
        "--email",
        dest="email",
        default=None,
        help="Target user email address (prompted interactively if omitted).",
    )
    return parser.parse_args(argv)


def _resolve_normalized_email(cli_email: str | None) -> str:
    """Collect and validate the target email address without echoing invalid raw input."""
    raw_email = cli_email if cli_email is not None else input("User email address: ")
    try:
        return str(_EMAIL_ADAPTER.validate_python(raw_email))
    except ValidationError as exc:
        messages = "; ".join(err.get("msg", "Invalid email address.") for err in exc.errors())
        raise ValueError(f"Email validation failed: {messages}") from None


def _prompt_validated_password() -> str:
    """Prompt twice with hidden input and enforce NectarDesk password rules."""
    new_password = getpass.getpass("New password (8-128 chars, hidden): ")
    confirm_password = getpass.getpass("Confirm new password (hidden): ")

    if new_password != confirm_password:
        raise ValueError("Passwords do not match.")
    if len(new_password) < 8 or len(new_password) > 128:
        raise ValueError("Password must be between 8 and 128 characters.")
    if not new_password.strip():
        raise ValueError("Password must not consist solely of whitespace.")
    return new_password


def reset_user_password(cli_email: str | None = None) -> int:
    """Safely update only password_hash for an existing user in nectardesk_db."""
    settings = get_settings()
    current_env = settings.APP_ENV.strip().lower()
    if current_env != EXPECTED_APP_ENV:
        print(
            f"Refusing to run reset_user_password.py when APP_ENV='{settings.APP_ENV}'. "
            f"Expected APP_ENV='{EXPECTED_APP_ENV}'.",
            file=sys.stderr,
        )
        return 1

    db = SessionLocal()
    try:
        current_db = db.execute(text("SELECT current_database()")).scalar_one()
        if current_db != EXPECTED_DEV_DATABASE:
            db.rollback()
            print(
                f"Refusing to run: connected to '{current_db}', expected '{EXPECTED_DEV_DATABASE}'.",
                file=sys.stderr,
            )
            return 1

        try:
            normalized_email = _resolve_normalized_email(cli_email)
        except ValueError as exc:
            db.rollback()
            print(str(exc), file=sys.stderr)
            return 1

        user = user_repository.get_by_email_ci(db, normalized_email)
        if user is None:
            db.rollback()
            print("User not found for the supplied email address.", file=sys.stderr)
            return 1

        locked_user = user_repository.get_by_id_for_update(db, user.id)
        if locked_user is None:
            db.rollback()
            print("Target user could not be locked or no longer exists.", file=sys.stderr)
            return 1

        try:
            new_password = _prompt_validated_password()
        except ValueError as exc:
            db.rollback()
            print(f"Password validation failed: {exc}", file=sys.stderr)
            return 1

        # Update only password_hash; role, company_id, is_active, and profile stay unchanged.
        locked_user.password_hash = hash_password(new_password)
        db.commit()
        db.refresh(locked_user)

        print(
            f"Password reset succeeded for user id={locked_user.id}, "
            f"email={locked_user.email}, role={locked_user.role}, "
            f"company_id={locked_user.company_id}, is_active={locked_user.is_active}"
        )
        if not locked_user.is_active:
            print("Note: this user account is currently inactive (is_active=False).")
        elif locked_user.role == UserRole.CUSTOMER.value and (
            locked_user.company is None or not locked_user.company.is_active
        ):
            print("Note: this Customer's company is currently inactive.")
        return 0
    except (KeyboardInterrupt, EOFError):
        db.rollback()
        print("\nPassword reset cancelled; no changes were saved.", file=sys.stderr)
        return 1
    except Exception as exc:
        db.rollback()
        print(f"Password reset failed safely ({type(exc).__name__}).", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    args = _parse_args()
    raise SystemExit(reset_user_password(cli_email=args.email))
