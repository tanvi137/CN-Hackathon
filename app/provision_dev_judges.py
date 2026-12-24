"""Provision exactly two judges only in the local development database.

Run inside the development app container with
``docker compose exec app python -m app.provision_dev_judges``.
Importing this module does not load application settings or connect to a DB.
"""

import getpass
import sys
import warnings

from sqlalchemy.engine import Connection, Engine, URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy import text


EXPECTED_ENVIRONMENT = "development"
EXPECTED_HOST = "db"
EXPECTED_PORT = 3306
EXPECTED_DATABASE = "hidden_scroll_dev"
ACCOUNT_COUNT = 2


class UnsafeDatabaseTargetError(Exception):
    """Raised when either the configured or connected DB is not the dev DB."""


def _validate_development_target(environment: str, database_url: URL | str | None) -> None:
    try:
        url = make_url(database_url) if isinstance(database_url, str) else database_url
        safe = (
            environment == EXPECTED_ENVIRONMENT
            and url is not None
            and url.get_backend_name() == "mysql"
            and url.host == EXPECTED_HOST
            and url.port == EXPECTED_PORT
            and url.database == EXPECTED_DATABASE
        )
    except (TypeError, ValueError):
        safe = False
    if not safe:
        raise UnsafeDatabaseTargetError


def provision_dev_judge(
    db: Session,
    *,
    environment: str,
    database_url: URL | str | None,
    full_name: str,
    email: str,
    password: str,
):
    """Check URL, session bind, and server-reported DB before using judge helper."""
    _validate_development_target(environment, database_url)
    try:
        bound = db.get_bind()
        if isinstance(bound, Engine):
            bound_engine = bound
        elif isinstance(bound, Connection):
            bound_engine = bound.engine
        else:
            raise UnsafeDatabaseTargetError
        _validate_development_target(environment, getattr(bound_engine, "url", None))

        # Verify the server-side database on this same session before any helper
        # can issue an INSERT. Do not include driver details in raised messages.
        connected_database = db.execute(text("SELECT DATABASE()")).scalar_one_or_none()
        if connected_database != EXPECTED_DATABASE:
            raise UnsafeDatabaseTargetError
    except UnsafeDatabaseTargetError:
        raise
    except Exception:
        raise UnsafeDatabaseTargetError from None

    # Reuse the established role, hashing, validation, and duplicate checks.
    from app.provision_judge import create_judge_account

    return create_judge_account(
        db,
        full_name=full_name,
        email=email,
        password=password,
    )


def _read_secret(prompt: str) -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        raise RuntimeError("A secure interactive terminal is required.") from None


def main() -> int:
    """Prompt for exactly two accounts, after validating dev configuration."""
    try:
        # Imported only after invoking the command; target is checked before
        # opening SessionLocal, and checked again against the live connection.
        from app.config import settings
        from app.database import SessionLocal, engine

        _validate_development_target(settings.ENVIRONMENT, engine.url)
        accounts = []
        for number in range(1, ACCOUNT_COUNT + 1):
            print(f"Temporary judge {number} of {ACCOUNT_COUNT}")
            full_name = input("Judge full name: ")
            email = input("Judge email: ")
            password = _read_secret("Password: ")
            confirmation = _read_secret("Confirm password: ")
            if password != confirmation:
                print("Passwords do not match.", file=sys.stderr)
                return 2
            accounts.append((full_name, email, password))

        with SessionLocal() as db:
            results = [
                provision_dev_judge(
                    db,
                    environment=settings.ENVIRONMENT,
                    database_url=settings.DATABASE_URL,
                    full_name=full_name,
                    email=email,
                    password=password,
                )
                for full_name, email, password in accounts
            ]
        for judge in results:
            print(f"Judge account created for {judge.email} (user ID {judge.id}).")
        return 0
    except UnsafeDatabaseTargetError:
        print(
            "Refusing to provision: target is not the verified development database.",
            file=sys.stderr,
        )
        return 1
    except (EOFError, KeyboardInterrupt):
        print("Judge provisioning cancelled.", file=sys.stderr)
        return 130
    except SQLAlchemyError:
        print("Development database unavailable; no further action was taken.", file=sys.stderr)
        return 1
    except Exception as error:
        # Avoid including exception reprs, which can contain connection details.
        from pydantic import ValidationError
        from app.provision_judge import DuplicateEmailError, ProvisioningError

        if isinstance(error, ValidationError):
            for issue in error.errors(include_input=False):
                print(issue.get("msg", "Invalid input."), file=sys.stderr)
            return 2
        if isinstance(error, DuplicateEmailError):
            print(str(error), file=sys.stderr)
            return 2
        if isinstance(error, ProvisioningError):
            print(str(error), file=sys.stderr)
            return 1
        print("Judge provisioning failed; no account was created.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
