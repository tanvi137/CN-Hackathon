"""Interactively provision an Admin account in the local Docker dev database.

Run from the project root with ``docker compose exec app python -m app.provision_admin``.
Importing this module never opens a database session or creates an account.
"""

import getpass
import sys
import warnings
from dataclasses import dataclass

from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.engine import Connection, Engine, URL
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import settings
from app.database import SessionLocal, engine
from app.models import User, UserRole
from app.schemas import UserRegister


EXPECTED_ENVIRONMENT = "development"
EXPECTED_HOST = "db"
EXPECTED_PORT = 3306
EXPECTED_DATABASE = "hidden_scroll_dev"


class DuplicateEmailError(Exception):
    """Raised when an account already uses the requested email address."""


class ProvisioningError(Exception):
    """Raised when the database cannot safely persist the new account."""


class UnsafeDatabaseTargetError(Exception):
    """Raised when the configured engine is not the Docker development database."""


@dataclass(frozen=True)
class ProvisionedAdmin:
    id: int
    email: str


def _validate_development_target(
    environment: str,
    database_url: URL | None,
) -> None:
    if (
        environment != EXPECTED_ENVIRONMENT
        or database_url is None
        or database_url.get_backend_name() != "mysql"
        or database_url.host != EXPECTED_HOST
        or database_url.port != EXPECTED_PORT
        or database_url.database != EXPECTED_DATABASE
    ):
        raise UnsafeDatabaseTargetError


def create_admin_account(
    db: Session,
    *,
    full_name: str,
    email: str,
    password: str,
) -> ProvisionedAdmin:
    """Validate and commit an Admin account in the supplied session."""
    try:
        bound = db.get_bind()
        if isinstance(bound, Engine):
            bound_engine = bound
        elif isinstance(bound, Connection):
            bound_engine = bound.engine
        else:
            raise UnsafeDatabaseTargetError
        _validate_development_target(
            settings.ENVIRONMENT,
            getattr(bound_engine, "url", None),
        )
    except UnsafeDatabaseTargetError:
        raise
    except Exception:
        # Missing or uninspectable binds fail closed before any SQL is issued.
        raise UnsafeDatabaseTargetError from None

    validated = UserRegister(
        full_name=full_name.strip(),
        email=email.strip(),
        password=password,
        role=UserRole.ADMIN,
    )
    normalized_email = str(validated.email).lower()

    try:
        existing = (
            db.query(User.id)
            .filter(func.lower(User.email) == normalized_email)
            .first()
        )
        if existing:
            raise DuplicateEmailError("An account with this email already exists.")

        admin = User(
            full_name=validated.full_name,
            email=normalized_email,
            password_hash=hash_password(validated.password),
            role=UserRole.ADMIN,
        )
        db.add(admin)
        db.flush()
        result = ProvisionedAdmin(id=admin.id, email=admin.email)
        db.commit()
        return result
    except DuplicateEmailError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        # Handle a concurrent insert without exposing database diagnostics.
        try:
            existing = (
                db.query(User.id)
                .filter(func.lower(User.email) == normalized_email)
                .first()
            )
        except SQLAlchemyError:
            existing = None
        if existing:
            raise DuplicateEmailError(
                "An account with this email already exists."
            ) from None
        raise ProvisioningError(
            "The database rejected the Admin account; no account was created."
        ) from None
    except SQLAlchemyError:
        db.rollback()
        raise ProvisioningError(
            "The database could not save the Admin account; no account was created."
        ) from None
    except Exception:
        db.rollback()
        raise ProvisioningError(
            "Admin account provisioning failed; no account was created."
        ) from None


def _validation_messages(error: ValidationError) -> list[str]:
    messages = []
    for issue in error.errors(include_input=False):
        field = ".".join(str(part) for part in issue.get("loc", ()))
        messages.append(f"{field}: {issue['msg']}" if field else issue["msg"])
    return messages


def _read_secret(prompt: str) -> str:
    """Require getpass's non-echoing terminal mode; never fall back to input()."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        raise ProvisioningError(
            "A secure interactive terminal is required to enter the password."
        ) from None


def main() -> int:
    """Run the guarded interactive Admin provisioning command."""
    try:
        _validate_development_target(settings.ENVIRONMENT, engine.url)

        full_name = input("Admin full name: ")
        email = input("Admin email: ")
        password = _read_secret("Password: ")
        confirmation = _read_secret("Confirm password: ")
        if password != confirmation:
            print("Passwords do not match.", file=sys.stderr)
            return 2

        with SessionLocal() as db:
            admin = create_admin_account(
                db,
                full_name=full_name,
                email=email,
                password=password,
            )
        print(f"Admin account created for {admin.email} (user ID {admin.id}).")
        return 0
    except UnsafeDatabaseTargetError:
        print(
            "Refusing to provision: the configured database is not the Docker development database.",
            file=sys.stderr,
        )
        return 1
    except ValidationError as error:
        for message in _validation_messages(error):
            print(message, file=sys.stderr)
        return 2
    except DuplicateEmailError as error:
        print(str(error), file=sys.stderr)
        return 2
    except ProvisioningError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        print("Admin account provisioning cancelled.", file=sys.stderr)
        return 130
    except SQLAlchemyError:
        print(
            "The configured database is unavailable; no account was created.",
            file=sys.stderr,
        )
        return 1
    except Exception:
        print(
            "Admin account provisioning failed; no account was created.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
