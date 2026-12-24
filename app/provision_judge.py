"""Interactively provision a Judge account using the configured database.

Run from the project root with ``python -m app.provision_judge``. Importing
this module never opens a database session or creates an account.
"""

import getpass
import sys
from dataclasses import dataclass
import warnings

from pydantic import ValidationError
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.database import SessionLocal
from app.models import User, UserRole
from app.schemas import UserRegister


class DuplicateEmailError(Exception):
    """Raised when an account already uses the requested email address."""


class ProvisioningError(Exception):
    """Raised when the database cannot safely persist the new account."""


@dataclass(frozen=True)
class ProvisionedJudge:
    id: int
    email: str


def create_judge_account(db: Session, *, full_name: str, email: str, password: str) -> ProvisionedJudge:
    """Validate and commit a Judge account in the supplied transaction session."""
    validated = UserRegister(
        full_name=full_name.strip(),
        email=email.strip(),
        password=password,
        role=UserRole.JUDGE,
    )
    normalized_email = str(validated.email).lower()

    try:
        existing = db.query(User.id).filter(func.lower(User.email) == normalized_email).first()
        if existing:
            raise DuplicateEmailError("An account with this email already exists.")

        judge = User(
            full_name=validated.full_name,
            email=normalized_email,
            password_hash=hash_password(validated.password),
            role=UserRole.JUDGE,
            is_active=False,
        )
        db.add(judge)
        db.flush()
        result = ProvisionedJudge(id=judge.id, email=judge.email)
        db.commit()
        return result
    except DuplicateEmailError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        # A concurrent operator may have inserted the same address after the
        # pre-check. Do not expose database diagnostics or submitted values.
        try:
            existing = db.query(User.id).filter(func.lower(User.email) == normalized_email).first()
        except SQLAlchemyError:
            existing = None
        if existing:
            raise DuplicateEmailError("An account with this email already exists.") from None
        raise ProvisioningError("The database rejected the Judge account; no account was created.") from None
    except SQLAlchemyError:
        db.rollback()
        raise ProvisioningError("The database could not save the Judge account; no account was created.") from None
    except Exception:
        db.rollback()
        raise ProvisioningError("Judge account provisioning failed; no account was created.") from None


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
        raise ProvisioningError("A secure interactive terminal is required to enter the password.") from None


def main() -> int:
    """Prompt for one account and provision it only when explicitly executed."""
    try:
        full_name = input("Judge full name: ")
        email = input("Judge email: ")
        password = _read_secret("Password: ")
        confirmation = _read_secret("Confirm password: ")
        if password != confirmation:
            print("Passwords do not match.", file=sys.stderr)
            return 2

        with SessionLocal() as db:
            judge = create_judge_account(
                db,
                full_name=full_name,
                email=email,
                password=password,
            )
        print(f"Judge account created for {judge.email} (user ID {judge.id}).")
        return 0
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
        print("Judge account provisioning cancelled.", file=sys.stderr)
        return 130
    except SQLAlchemyError:
        # Keep driver messages and connection details out of interactive output.
        print("The configured database is unavailable; no account was created.", file=sys.stderr)
        return 1
    except Exception:
        # Keep unexpected driver/library details and any submitted values out
        # of the operator-facing output.
        print("Judge account provisioning failed; no account was created.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
