"""Interactive development-only CLI script to bootstrap the first Admin account.

Usage (from repository root):
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\bootstrap_admin.py
"""

from __future__ import annotations

import getpass
from pathlib import Path
import sys

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import User  # noqa: E402
from app.repositories import user_repository  # noqa: E402
from app.schemas.user import UserCreateRequest  # noqa: E402

EXPECTED_DEV_DATABASE = "nectardesk_db"
# Fixed 64-bit key ("NDADMIN" ASCII hex) for pg_advisory_xact_lock serialization.
_BOOTSTRAP_ADVISORY_LOCK_KEY = 0x4E4441444D494E


def _prompt_validated_admin() -> UserCreateRequest:
    """Interactively collect and validate Admin details without echoing passwords."""
    full_name = input("Admin full name (2-150 chars): ").strip()
    email = input("Admin email address: ").strip()
    password = getpass.getpass("Admin password (8-128 chars, hidden): ")
    confirm_password = getpass.getpass("Confirm password (hidden): ")

    if password != confirm_password:
        raise ValueError("Passwords do not match.")

    return UserCreateRequest(
        full_name=full_name,
        email=email,
        password=password,
        role=UserRole.ADMIN,
        is_active=True,
        is_available_for_assignment=False,
    )


def bootstrap_admin() -> int:
    """Verify development safeguards and insert the initial Admin inside one transaction."""
    settings = get_settings()
    if settings.APP_ENV.strip().lower() == "production":
        print("Refusing to run bootstrap_admin.py when APP_ENV=production.", file=sys.stderr)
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

        # Hold a transaction-level advisory lock through commit/rollback so concurrent
        # bootstrap runs serialize even when zero Admin rows exist yet.
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _BOOTSTRAP_ADVISORY_LOCK_KEY},
        )

        existing_admin_id = db.scalar(
            select(User.id)
            .where(User.role == UserRole.ADMIN.value)
            .order_by(User.id.asc())
            .limit(1)
            .with_for_update()
        )
        if existing_admin_id is not None:
            db.rollback()
            print(
                f"Refusing to create Admin: an Admin account already exists (user id={existing_admin_id}).",
                file=sys.stderr,
            )
            return 1

        try:
            validated = _prompt_validated_admin()
        except ValidationError as exc:
            db.rollback()
            details = "; ".join(
                f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            )
            print(f"Input validation failed: {details}", file=sys.stderr)
            return 1
        except ValueError as exc:
            db.rollback()
            print(f"Input validation failed: {exc}", file=sys.stderr)
            return 1

        if user_repository.get_by_email_ci(db, validated.email) is not None:
            db.rollback()
            print("Refusing to create Admin: an account with this email already exists.", file=sys.stderr)
            return 1

        password_hash = hash_password(validated.password)
        created_user = user_repository.create(
            db,
            company_id=None,
            full_name=validated.full_name,
            email=validated.email,
            password_hash=password_hash,
            role=UserRole.ADMIN,
            is_active=True,
            is_available_for_assignment=False,
        )
        db.commit()
        db.refresh(created_user)
        print(
            f"Created initial Admin account: id={created_user.id}, "
            f"email={created_user.email}, role={created_user.role}, "
            f"is_active={created_user.is_active}"
        )
        return 0
    except IntegrityError:
        db.rollback()
        print("Database uniqueness constraint prevented creating the Admin account.", file=sys.stderr)
        return 1
    except Exception as exc:
        db.rollback()
        print(f"Bootstrap failed safely ({type(exc).__name__}).", file=sys.stderr)
        return 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(bootstrap_admin())
