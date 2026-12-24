"""Safe database URL selection for explicitly targeted Alembic runs."""

import os
from collections.abc import Mapping

from sqlalchemy.engine import make_url


def resolve_migration_database_url(
    default_url: str,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Return the normal URL unless the isolated MySQL test target is selected.

    Test-target mode intentionally has no fallback: it requires an explicit test
    URL and validates both the database name and local Compose endpoint before
    Alembic can create an engine.
    """
    environ = os.environ if environ is None else environ
    target = environ.get("ALEMBIC_TARGET")
    if target is None:
        return default_url
    if target != "mysql-test":
        raise RuntimeError("ALEMBIC_TARGET must be 'mysql-test' when specified")

    test_url = environ.get("MYSQL_TEST_DATABASE_URL")
    if not test_url:
        raise RuntimeError(
            "MYSQL_TEST_DATABASE_URL is required when ALEMBIC_TARGET=mysql-test"
        )
    try:
        parsed_url = make_url(test_url)
    except Exception:
        raise RuntimeError("MYSQL_TEST_DATABASE_URL is malformed") from None

    if parsed_url.drivername != "mysql+pymysql":
        raise RuntimeError("MySQL test migrations require the mysql+pymysql driver")
    if parsed_url.database != "hidden_scroll_test":
        raise RuntimeError(
            "MySQL test migrations require the exact hidden_scroll_test database"
        )
    if parsed_url.host not in {"127.0.0.1", "localhost", "::1"} or parsed_url.port != 3308:
        raise RuntimeError(
            "MySQL test migrations require the local test service at loopback port 3308"
        )
    return test_url
