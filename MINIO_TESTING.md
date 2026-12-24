# Isolated MinIO adapter test

This setup is only for local S3 adapter testing. It has one MinIO service, no external Compose networks, no application/MySQL/Redis/ClamAV services, loopback-only host ports, and its own explicitly named data volume. It does not read `.env` or `.env.compose`.

## Image and architecture

MinIO Community Edition is now source-only according to the [upstream project](https://github.com/minio/minio/blob/master/README.md). This test uses the pinned `dappros/minio:RELEASE.2025-09-07T16-13-09Z` mirror. Docker Hub describes this tag as an unmodified copy of that upstream release and explicitly lists `linux/amd64` and `linux/arm64` platforms: [image/tag details](https://hub.docker.com/r/dappros/minio).

The mirror is not published by MinIO, Inc. It is selected only for isolated compatibility testing. Before starting it, verify the remote manifest from the Mac that will run Docker:

```sh
docker buildx imagetools inspect dappros/minio:RELEASE.2025-09-07T16-13-09Z
```

Confirm `linux/arm64` appears. This workspace could not query Docker Hub's registry directly because DNS/network access to `registry-1.docker.io` is unavailable; the platform check here is based on the publisher's Docker Hub tag listing, not a local pull or runtime check.

## Protected test credentials and startup

Run in a local terminal without shell tracing (`set -x`). Enter newly generated, test-only values when prompted. The password prompt does not echo input and neither value is written to a file:

```sh
read -r -p 'Test-only MinIO root username: ' MINIO_TEST_ROOT_USER
read -r -s -p 'Test-only MinIO root password: ' MINIO_TEST_ROOT_PASSWORD
printf '\n'
export MINIO_TEST_ROOT_USER MINIO_TEST_ROOT_PASSWORD
```

Check Docker access, that the dedicated volume name is not already present, and that the host ports are still free. If Docker is unavailable, the volume check cannot complete; do not start the project until it can:

```sh
docker info >/dev/null
if docker volume inspect mission02-hidden-scroll-minio-test-data >/dev/null 2>&1; then
  printf 'STOP: dedicated MinIO test volume already exists; inspect it before proceeding.\n'
  exit 1
fi
for port in 9002 9003; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    printf 'STOP: port %s is occupied.\n' "$port"
    exit 1
  fi
done
```

Validate Compose with non-secret placeholders. `/dev/null` is supplied explicitly so Compose does not load a project `.env` file:

```sh
MINIO_TEST_ROOT_USER=validation-only-user \
MINIO_TEST_ROOT_PASSWORD=validation-only-password \
  docker compose --env-file /dev/null \
    -p mission02-hidden-scroll-minio-test \
    -f docker-compose.minio-test.yml config --quiet
```

After confirming the platform, volume absence, and port availability, start only this isolated service:

```sh
docker compose --env-file /dev/null \
  -p mission02-hidden-scroll-minio-test \
  -f docker-compose.minio-test.yml up -d minio-test
```

## Health checks

The API and console are bound to host loopback at ports 9002 and 9003. Check readiness and the console response:

```sh
curl -fsS http://127.0.0.1:9002/minio/health/live
curl -fsS http://127.0.0.1:9002/minio/health/ready
curl -sSI http://127.0.0.1:9003/ | head -n 1
docker compose --env-file /dev/null \
  -p mission02-hidden-scroll-minio-test \
  -f docker-compose.minio-test.yml ps
```

The health endpoints should return success; the console should return an HTTP response. `ps` should list only the MinIO test service for this project. Do not print container environment or run `docker inspect` with environment fields.

## S3 adapter test configuration

Use a fresh temporary working directory so Pydantic Settings cannot discover the project `.env`. Configure an ephemeral SQLite database, a dedicated bucket, a unique test prefix, and the loopback MinIO endpoint. The adapter reads AWS-compatible credentials from the standard AWS environment variables; map only the test-only values entered above:

```sh
PROJECT_ROOT="$PWD"
TEST_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/mission02-minio-test.XXXXXX")"
export ENVIRONMENT=test
export DATABASE_URL="sqlite:///$TEST_ROOT/minio-test.sqlite3"
export UPLOAD_STORAGE_BACKEND=s3
export S3_ENDPOINT_URL=http://127.0.0.1:9002
export S3_BUCKET=hidden-scroll-minio-test
export S3_REGION=us-east-1
export S3_PREFIX="stage2/$(date -u +%Y%m%dT%H%M%SZ)"
export AWS_ACCESS_KEY_ID="$MINIO_TEST_ROOT_USER"
export AWS_SECRET_ACCESS_KEY="$MINIO_TEST_ROOT_PASSWORD"
export AWS_DEFAULT_REGION=us-east-1
export AWS_EC2_METADATA_DISABLED=true
cd "$TEST_ROOT"
```

Create only the dedicated bucket using boto3 and the configured loopback endpoint. If it already exists, stop and inspect rather than reusing it:

```sh
PYTHONPATH="$PROJECT_ROOT" python - <<'PY'
import boto3
import os

client = boto3.client(
    "s3",
    endpoint_url=os.environ["S3_ENDPOINT_URL"],
    region_name=os.environ["S3_REGION"],
)
client.create_bucket(Bucket=os.environ["S3_BUCKET"])
print("Created dedicated MinIO test bucket")
PY
```

With the temporary environment above configured and the current directory still set to `TEST_ROOT`, run the live adapter integration module explicitly:

```sh
STAGE2_MINIO_INTEGRATION=1 \
PYTHONPATH="$PROJECT_ROOT" \
  "$PROJECT_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider \
  "$PROJECT_ROOT/tests/test_minio_integration.py"
```

The module checks its opt-in flag and all safety settings before importing `app.storage` or making any S3 request. It requires the exact test bucket, test environment, temporary SQLite file under the temporary working directory, loopback HTTP endpoint on port 9002, test-only credentials from the shell, and a prefix under `stage2/`. It only removes the unique object it created; it never creates or deletes a bucket. The normal suite skips the module unless the opt-in flag is exactly `1`.

The adapter module tests storage operations directly. API upload/download authorization is covered separately by `tests/test_minio_api_integration.py`, which is also explicitly opted in below and uses the real S3 adapter. The ordinary API fixture uses local storage; it does not replace storage in the separately opted-in MinIO API module.

## Separately opted-in API authorization integration

The route integration test uses the same guarded environment above, but requires the exact endpoint `http://127.0.0.1:9002`. It has its own flag and remains skipped during normal test runs. The test uses the actual `get_document_storage()` dependency and S3 adapter; it replaces only the database dependency with the configured temporary SQLite database, the malware scanner with a clean fixture, and the rate-limit store with the normal development/test no-store behavior. It does not disable route authentication or ownership/assignment checks.

Before running the API test, ensure `REDIS_URL` is unset; the application middleware otherwise initializes its own rate-limit store outside FastAPI dependency overrides. The test refuses to import the app if `REDIS_URL` is present.

From the same temporary working directory and with the same shell-only test variables configured, run this command only when ready to exercise API behavior against MinIO:

```sh
STAGE2_MINIO_API_INTEGRATION=1 \
PYTHONPATH="$PROJECT_ROOT" \
  "$PROJECT_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider \
  "$PROJECT_ROOT/tests/test_minio_api_integration.py"
```

It covers owner upload/download, unrelated participant denial, assigned versus unassigned judge access, the existing admin download policy, quarantine-path denial, non-clean scan-state denial, invalid upload rejection, and failed-scan state/cleanup. Each test verifies an initially empty random `stage2/.../api-<random>` namespace and cleanup lists/deletes objects only within that namespace. It never creates or deletes the bucket. This API integration command is intentionally not part of normal tests and must be run separately from the adapter integration command.

## Stop and cleanup

Stop and remove only the service in this named project. `down` without `-v` preserves the test volume:

```sh
docker compose --env-file /dev/null \
  -p mission02-hidden-scroll-minio-test \
  -f docker-compose.minio-test.yml down
```

Only after verifying that the named MinIO test volume contains no data needed for further tests, remove that exact test volume (this is the only destructive cleanup command in this guide):

```sh
docker volume rm mission02-hidden-scroll-minio-test-data
```

Remove only the temporary test directory created by `mktemp`, after checking that `TEST_ROOT` still points to the expected `mission02-minio-test.*` directory:

```sh
TEST_PARENT="${TMPDIR:-/tmp}"
TEST_BASE="$(basename "$TEST_ROOT")"
if [ -d "$TEST_ROOT" ] && [ ! -L "$TEST_ROOT" ] \
  && [ "$(dirname "$TEST_ROOT")" = "$TEST_PARENT" ]; then
  case "$TEST_BASE" in
    mission02-minio-test.*) rm -rf "$TEST_ROOT" ;;
    *) printf 'STOP: TEST_ROOT is not the expected temporary test directory.\n'; exit 1 ;;
  esac
else
  printf 'STOP: TEST_ROOT is not the expected temporary test directory.\n'
  exit 1
fi
unset MINIO_TEST_ROOT_USER MINIO_TEST_ROOT_PASSWORD
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION AWS_EC2_METADATA_DISABLED
unset ENVIRONMENT DATABASE_URL UPLOAD_STORAGE_BACKEND S3_ENDPOINT_URL S3_BUCKET S3_REGION S3_PREFIX
```

Never use `docker compose down -v`, prune commands, or a volume/database name from the regular development Compose project for this test.
