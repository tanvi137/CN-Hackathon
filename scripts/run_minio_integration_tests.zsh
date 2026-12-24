#!/bin/zsh

# Run only the project's opt-in MinIO adapter and API tests. Credentials must
# already be exported by the invoking local shell; values are never printed.
setopt ERR_EXIT NO_UNSET PIPE_FAIL NO_XTRACE
umask 077

SCRIPT_DIR="${0:A:h}"
PROJECT_ROOT="${SCRIPT_DIR:h}"
PYTHON="$PROJECT_ROOT/.venv/bin/python"

stop() {
  print -u2 -- "STOP: $1"
  exit 1
}

[[ -x "$PYTHON" ]] || stop "project .venv Python is unavailable."
[[ -n "${MINIO_TEST_ROOT_USER:-}" ]] || stop "MINIO_TEST_ROOT_USER is not exported in this Terminal."
[[ -n "${MINIO_TEST_ROOT_PASSWORD:-}" ]] || stop "MINIO_TEST_ROOT_PASSWORD is not exported in this Terminal."

TMP_PARENT="$(cd /tmp && pwd -P)"
TEST_ROOT=""

cleanup() {
  if [[ -n "$TEST_ROOT" ]]; then
    if [[ -d "$TEST_ROOT" && ! -L "$TEST_ROOT" \
      && "$TEST_ROOT" == "$TMP_PARENT"/mission02-minio-run.* \
      && "$TEST_ROOT" != "$PROJECT_ROOT"/* ]]; then
      rm -rf -- "$TEST_ROOT"
    else
      print -u2 -- "Cleanup refused: temporary directory did not match the expected isolated path."
    fi
  fi
}
trap cleanup EXIT

# Remove ambient providers and endpoint overrides. The only AWS credentials
# exposed to child processes below are the explicitly exported MinIO test pair.
unset AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ROLE_ARN AWS_WEB_IDENTITY_TOKEN_FILE \
  AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI \
  AWS_SESSION_TOKEN AWS_ENDPOINT_URL AWS_ENDPOINT_URL_S3 AWS_CONFIG_FILE \
  AWS_SHARED_CREDENTIALS_FILE BOTO_CONFIG REDIS_URL \
  HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy 2>/dev/null || true

export ENVIRONMENT=test
export UPLOAD_STORAGE_BACKEND=s3
export S3_BUCKET=hidden-scroll-minio-test
export S3_REGION=us-east-1
export S3_ENDPOINT_URL=http://127.0.0.1:9002
export S3_PREFIX="stage2/$(date -u +%Y%m%dT%H%M%SZ)-$$"
export AWS_ACCESS_KEY_ID="$MINIO_TEST_ROOT_USER"
export AWS_SECRET_ACCESS_KEY="$MINIO_TEST_ROOT_PASSWORD"
export AWS_DEFAULT_REGION=us-east-1
export AWS_EC2_METADATA_DISABLED=true
export STAGE2_MINIO_INTEGRATION=1
export STAGE2_MINIO_API_INTEGRATION=1

[[ "$AWS_ACCESS_KEY_ID" == "$MINIO_TEST_ROOT_USER" \
  && "$AWS_SECRET_ACCESS_KEY" == "$MINIO_TEST_ROOT_PASSWORD" ]] \
  || stop "AWS credentials do not match the exported MinIO test credentials."
[[ -z "${REDIS_URL:-}" ]] || stop "REDIS_URL must be unset."
[[ "$ENVIRONMENT" == test && "$UPLOAD_STORAGE_BACKEND" == s3 ]] \
  || stop "test environment or S3 backend setting is invalid."
[[ "$S3_BUCKET" == hidden-scroll-minio-test && "$S3_REGION" == us-east-1 ]] \
  || stop "bucket or region does not match the isolated MinIO setup."
[[ "$S3_ENDPOINT_URL" == http://127.0.0.1:9002 ]] \
  || stop "endpoint does not match the isolated loopback MinIO service."
[[ "$S3_PREFIX" == stage2/* && "$S3_PREFIX" != *..* ]] \
  || stop "prefix is not a safe stage2/ namespace."
[[ "$STAGE2_MINIO_INTEGRATION" == 1 && "$STAGE2_MINIO_API_INTEGRATION" == 1 ]] \
  || stop "both MinIO opt-in flags must be enabled."
[[ "$AWS_EC2_METADATA_DISABLED" == true && "$AWS_DEFAULT_REGION" == us-east-1 ]] \
  || stop "AWS metadata protection or region setting is invalid."

for ambient in AWS_PROFILE AWS_DEFAULT_PROFILE AWS_ROLE_ARN AWS_WEB_IDENTITY_TOKEN_FILE \
  AWS_CONTAINER_CREDENTIALS_RELATIVE_URI AWS_CONTAINER_CREDENTIALS_FULL_URI \
  AWS_SESSION_TOKEN AWS_ENDPOINT_URL AWS_ENDPOINT_URL_S3 AWS_CONFIG_FILE \
  AWS_SHARED_CREDENTIALS_FILE BOTO_CONFIG REDIS_URL; do
  [[ -z "${(P)ambient:-}" ]] || stop "unsafe ambient setting remains: $ambient."
done

TEST_ROOT="$(mktemp -d "$TMP_PARENT/mission02-minio-run.XXXXXX")"
[[ "$TEST_ROOT" != "$PROJECT_ROOT"/* ]] || stop "temporary test directory resolved inside the project."
[[ ! -e "$TEST_ROOT/.env" && ! -e "$TEST_ROOT/.env.compose" ]] \
  || stop "temporary test directory contains an environment file."

export DATABASE_URL="sqlite:///$TEST_ROOT/minio-test.sqlite3"
export PYTHONPATH="$PROJECT_ROOT"
export PYTHONDONTWRITEBYTECODE=1
cd "$TEST_ROOT"

# Check all non-network safety conditions before contacting MinIO. Importing
# the app here is local-only and also confirms the API fixture has no storage
# dependency override before its first S3 request.
"$PYTHON" - <<'PY'
import os
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy.engine import make_url

from app.main import app
from app.routers.submissions import get_document_storage

endpoint = urlsplit(os.environ["S3_ENDPOINT_URL"])
database = make_url(os.environ["DATABASE_URL"])
db_path = Path(database.database).resolve()
cwd = Path.cwd().resolve()
checks = (
    os.environ["ENVIRONMENT"] == "test",
    os.environ["UPLOAD_STORAGE_BACKEND"] == "s3",
    os.environ["S3_BUCKET"] == "hidden-scroll-minio-test",
    os.environ["S3_REGION"] == "us-east-1",
    os.environ["S3_ENDPOINT_URL"] == "http://127.0.0.1:9002",
    os.environ["S3_PREFIX"].startswith("stage2/") and ".." not in Path(os.environ["S3_PREFIX"]).parts,
    endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1" and endpoint.port == 9002,
    database.drivername.startswith("sqlite") and db_path.is_relative_to(cwd),
    bool(os.environ.get("MINIO_TEST_ROOT_USER"))
    and bool(os.environ.get("MINIO_TEST_ROOT_PASSWORD"))
    and os.environ["AWS_ACCESS_KEY_ID"] == os.environ["MINIO_TEST_ROOT_USER"]
    and os.environ["AWS_SECRET_ACCESS_KEY"] == os.environ["MINIO_TEST_ROOT_PASSWORD"],
    os.environ.get("AWS_EC2_METADATA_DISABLED", "").lower() == "true",
    os.environ.get("AWS_DEFAULT_REGION") == "us-east-1",
    not os.environ.get("REDIS_URL"),
    "STAGE2_MINIO_INTEGRATION" in os.environ
    and os.environ["STAGE2_MINIO_INTEGRATION"] == "1",
    "STAGE2_MINIO_API_INTEGRATION" in os.environ
    and os.environ["STAGE2_MINIO_API_INTEGRATION"] == "1",
    get_document_storage not in app.dependency_overrides,
    not (cwd / ".env").exists() and not (cwd / ".env.compose").exists(),
)
if not all(checks):
    raise SystemExit("STOP: one or more MinIO test safety checks failed.")
print("MinIO test safety checks passed; credentials were not displayed.")
PY

# Readiness and bucket-head checks are read-only and target only the fixed
# loopback service and dedicated test bucket. Never create/delete a bucket here.
curl --noproxy '*' -fsS "$S3_ENDPOINT_URL/minio/health/ready" -o /dev/null \
  || stop "isolated MinIO readiness check failed."
"$PYTHON" - <<'PY'
import os
import sys

import boto3

try:
    boto3.client(
        "s3",
        endpoint_url=os.environ["S3_ENDPOINT_URL"],
        region_name=os.environ["S3_REGION"],
    ).head_bucket(Bucket=os.environ["S3_BUCKET"])
except Exception:
    print("STOP: dedicated test bucket is unavailable; no bucket was created.", file=sys.stderr)
    raise SystemExit(1)
print("Dedicated MinIO test bucket is reachable.")
PY

setopt NO_ERR_EXIT
"$PYTHON" -m pytest -q -p no:cacheprovider --basetemp "$TEST_ROOT/pytest-adapter" \
  "$PROJECT_ROOT/tests/test_minio_integration.py"
adapter_status=$?
"$PYTHON" -m pytest -q -p no:cacheprovider --basetemp "$TEST_ROOT/pytest-api" \
  "$PROJECT_ROOT/tests/test_minio_api_integration.py"
api_status=$?
setopt ERR_EXIT

if (( adapter_status != 0 || api_status != 0 )); then
  print -u2 -- "MinIO test result: adapter exit=$adapter_status, API exit=$api_status."
  exit 1
fi
print -- "Both opted-in MinIO integration modules passed."
