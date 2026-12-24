"""Provision a Judge account only in the local staging database.

Run from the project root with ``.venv/bin/python -m app.provision_stage_judge``.
Importing this module never loads application settings or provisions an account.
"""

import importlib
import os
import sys

from dotenv import dotenv_values
from sqlalchemy.engine import URL, make_url


EXPECTED_HOST = "127.0.0.1"
EXPECTED_PORT = 3306
EXPECTED_DATABASE = "hidden_scroll_stage_existing"


class StageConfigurationError(Exception):
    """Raised when the configured URL cannot safely supply staging credentials."""


class UnsafeStageTargetError(Exception):
    """Raised when an engine does not point to the exact staging target."""


def _validate_stage_url(url: URL) -> None:
    if (
        url.get_backend_name() != "mysql"
        or url.host != EXPECTED_HOST
        or url.port != EXPECTED_PORT
        or url.database != EXPECTED_DATABASE
    ):
        raise UnsafeStageTargetError


def _stage_url_from_dotenv() -> URL:
    configured_url = dotenv_values(".env").get("DATABASE_URL")
    if not configured_url:
        raise StageConfigurationError

    try:
        source_url = make_url(configured_url)
    except Exception:
        raise StageConfigurationError from None

    if (
        source_url.get_backend_name() != "mysql"
        or source_url.username is None
        or source_url.password is None
    ):
        raise StageConfigurationError

    target_url = source_url.set(
        host=EXPECTED_HOST,
        port=EXPECTED_PORT,
        database=EXPECTED_DATABASE,
        query={},
    )
    _validate_stage_url(target_url)
    return target_url


def _load_application_module(module_name: str):
    return importlib.import_module(module_name)


def main() -> int:
    """Apply temporary stage settings, validate the engine, then provision."""
    original_env = {
        key: (key in os.environ, os.environ.get(key))
        for key in ("DATABASE_URL", "ENVIRONMENT")
    }
    exit_code = 1
    restore_failed = False

    try:
        target_url = _stage_url_from_dotenv()

        # Keep these process-local values in place while Settings validates and
        # while the existing provisioner uses the SessionLocal engine.
        os.environ["DATABASE_URL"] = target_url.render_as_string(
            hide_password=False
        )
        os.environ["ENVIRONMENT"] = "test"

        database_module = _load_application_module("app.database")
        _validate_stage_url(database_module.engine.url)

        # Import and invoke the existing secure, validated provisioning flow
        # only after confirming the final SQLAlchemy engine target.
        provision_module = _load_application_module("app.provision_judge")
        exit_code = provision_module.main()
    except UnsafeStageTargetError:
        print(
            "Refusing to provision: the database target is not the local staging database.",
            file=sys.stderr,
        )
    except StageConfigurationError:
        print(
            "Staging database configuration is unavailable or invalid.",
            file=sys.stderr,
        )
    except Exception:
        # Never expose settings, URL credentials, or driver exception details.
        print(
            "Staging Judge provisioning could not continue.",
            file=sys.stderr,
        )
    finally:
        for key, (was_set, previous_value) in original_env.items():
            try:
                if was_set:
                    os.environ[key] = previous_value
                else:
                    os.environ.pop(key, None)
            except Exception:
                restore_failed = True

    if restore_failed:
        print(
            "Could not restore temporary process settings.",
            file=sys.stderr,
        )
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
