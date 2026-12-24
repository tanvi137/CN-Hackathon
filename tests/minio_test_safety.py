"""Shared preflight for opt-in tests against the isolated local MinIO service."""

import os
from pathlib import Path
from urllib.parse import urlsplit


def require_minio_test_configuration(*, exact_endpoint: str | None = None) -> None:
    # Pydantic Settings reads .env relative to the current directory. Require a
    # temporary working directory before importing any application modules.
    if (Path.cwd() / ".env").exists():
        raise RuntimeError("Run MinIO integration tests from a temporary directory without .env.")

    if os.environ.get("ENVIRONMENT") != "test":
        raise RuntimeError("MinIO integration tests require ENVIRONMENT=test.")
    if os.environ.get("S3_BUCKET") != "hidden-scroll-minio-test":
        raise RuntimeError("MinIO integration tests require the dedicated test bucket.")
    if os.environ.get("S3_REGION") != "us-east-1":
        raise RuntimeError("MinIO integration tests require the configured local test region.")
    prefix = os.environ.get("S3_PREFIX", "")
    if not prefix.startswith("stage2/") or ".." in Path(prefix).parts:
        raise RuntimeError("MinIO integration tests require an isolated stage2/ prefix.")

    endpoint = os.environ.get("S3_ENDPOINT_URL", "")
    try:
        parsed = urlsplit(endpoint)
        port = parsed.port
    except ValueError:
        raise RuntimeError("MinIO integration tests require the local loopback endpoint.") from None
    allowed_hosts = {"127.0.0.1", "localhost", "::1"}
    if (
        parsed.scheme != "http"
        or parsed.hostname not in allowed_hosts
        or port != 9002
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or (exact_endpoint is not None and endpoint != exact_endpoint)
    ):
        raise RuntimeError("MinIO integration tests require the local loopback endpoint on port 9002.")

    database_url = os.environ.get("DATABASE_URL", "")
    if not database_url.startswith("sqlite:"):
        raise RuntimeError("MinIO integration tests require a temporary SQLite DATABASE_URL.")
    from sqlalchemy.engine import make_url

    try:
        database_path = make_url(database_url).database
    except Exception:
        raise RuntimeError("MinIO integration tests require a valid temporary SQLite URL.") from None
    if not database_path or database_path == ":memory:":
        raise RuntimeError("MinIO integration tests require a temporary SQLite file under the test directory.")
    resolved_db = Path(database_path).resolve()
    if not resolved_db.is_relative_to(Path.cwd().resolve()):
        raise RuntimeError("MinIO integration SQLite database must be under the temporary working directory.")

    # With both AWS environment keys present boto3 uses its environment
    # provider. Explicitly reject profiles/roles so no credential fallback is
    # possible; values are compared but never logged or included in errors.
    minio_user = os.environ.get("MINIO_TEST_ROOT_USER", "")
    minio_password = os.environ.get("MINIO_TEST_ROOT_PASSWORD", "")
    if (
        not minio_user
        or not minio_password
        or os.environ.get("AWS_ACCESS_KEY_ID") != minio_user
        or os.environ.get("AWS_SECRET_ACCESS_KEY") != minio_password
        or os.environ.get("AWS_EC2_METADATA_DISABLED", "").lower() != "true"
    ):
        raise RuntimeError("MinIO integration tests require the dedicated test credentials in the shell environment.")
    if any(
        os.environ.get(name)
        for name in (
            "AWS_PROFILE",
            "AWS_DEFAULT_PROFILE",
            "AWS_ROLE_ARN",
            "AWS_WEB_IDENTITY_TOKEN_FILE",
            "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
            "AWS_CONTAINER_CREDENTIALS_FULL_URI",
            "AWS_SESSION_TOKEN",
        )
    ):
        raise RuntimeError("Unset AWS profile, role, container, and session-token overrides for MinIO tests.")
