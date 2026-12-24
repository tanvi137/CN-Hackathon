# Production deployment and database adoption

This guide covers the FastAPI service and its production dependencies. It does not apply migrations or touch production data. Do not place actual credentials in this guide, `.env.example`, source control, shell history, or image layers.

## Architecture and controls

- FastAPI provides the API, server-side role/resource checks, request IDs, structured logs, and JSON error envelopes.
- PyJWT signs and verifies tokens using a fixed HS256 allowlist. Tokens require `exp`, `sub`, and `role`; unexpected claims are rejected. New password hashes use bcrypt-SHA256; existing bcrypt hashes remain verifiable.
- Redis supplies atomic fixed-window counters shared across workers over TLS (`rediss://`) in production. Login uses separate IP and HMAC-fingerprinted account buckets; registration uses IP; document uploads use IP at the ASGI boundary and authenticated user ID in the endpoint. The configured defaults are 5 login attempts/minute/IP, 5/account, 3 registrations/minute/IP, 30 uploads/minute/IP, and 10/user. `429` includes `Retry-After`. Configured Redis failure fails closed with `503`; production cannot start without Redis.
- Uploads are read in bounded chunks into a private temporary file, content-checked, written under a quarantine key, synchronously scanned through ClamAV INSTREAM, and only copied to a clean key on a clean result. Pending, infected, failed, and clean states are stored on the submission. Downloads require a clean state plus existing team/assignment authorization and stream as octet-stream attachments with `nosniff` and private caching.
- Participant attachment downloads require team membership even after sealing. Judges require an assignment to that sealed submission; administrators may download clean documents. A sealed submission does not make its attachment public to other participants.
- `LocalPrivateStorage` is for development or a deliberately shared durable volume. `S3PrivateStorage` uses private object keys and S3-compatible APIs; it never returns public URLs. Configure bucket public-access blocking, encryption, lifecycle, versioning, IAM permissions, and backups outside this application.
- MySQL `DATETIME` stores UTC wall-clock values; Python reads reattach UTC and API timestamps serialize as RFC3339 with `Z`. Timestamp migration does not rewrite existing values.

## Environment variable names

Required in production:

`ENVIRONMENT`, `DATABASE_URL`, `SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`, `CORS_ORIGINS`, `REDIS_URL`, `UPLOAD_STORAGE_BACKEND`, `MALWARE_SCANNER`, `CLAMAV_HOST`.

For local filesystem storage also set `UPLOAD_STORAGE_PATH`. For S3-compatible storage set `S3_BUCKET` and `S3_REGION`; optionally set `S3_ENDPOINT_URL` and `S3_PREFIX`. S3 endpoints must use HTTPS in production. HTTP endpoints are accepted only when `ENVIRONMENT=development` or `ENVIRONMENT=test` is explicitly configured. The boto3 client uses bounded `S3_CONNECT_TIMEOUT_SECONDS` (default 3, max 60), `S3_READ_TIMEOUT_SECONDS` (default 30, max 300), and `S3_MAX_ATTEMPTS` (default 3, max 5; includes the initial request) settings. Use workload identity/role credentials where available; otherwise supply the storage provider’s credential variables through its secret manager. The application does not log their values.

Optional policy/capacity variables: `LOGIN_IP_LIMIT`, `LOGIN_ACCOUNT_LIMIT`, `REGISTER_IP_LIMIT`, `UPLOAD_IP_LIMIT`, `UPLOAD_USER_LIMIT`, `RATE_LIMIT_WINDOW_SECONDS`, `CLAMAV_PORT`, `CLAMAV_SCAN_TIMEOUT_SECONDS` (default 30 seconds, maximum 300), `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_SECONDS`, `S3_CONNECT_TIMEOUT_SECONDS`, `S3_READ_TIMEOUT_SECONDS`, and `S3_MAX_ATTEMPTS`. `CLAMAV_SCAN_TIMEOUT_SECONDS` bounds the complete ClamAV socket protocol exchange, including connection, streaming, and response reads. A timeout or socket failure records a failed scan; it never makes a file downloadable. `ALGORITHM` is fixed to `HS256`. CORS origins in production must be exact HTTPS origins; wildcard origins are rejected. The API uses bearer authorization headers rather than cookies.

## Local development

1. Install development dependencies with `pip install -r requirements-dev.txt`.
2. Create `.env` only if one does not already exist; use `.env.example` as the template. SQLite and no Redis are allowed only in development/test. In that explicit mode rate limiting is disabled; production settings reject a missing Redis URL.
3. For dependency-backed local testing, copy `.env.compose.example` to a separate `.env.compose` file only if it does not exist. Replace placeholders locally, keeping the MySQL app password URL-safe or percent-encoding it in the resulting database URL.
4. Start the local MySQL, Redis, ClamAV and API services with `docker compose --env-file .env.compose up --build`. MySQL, Redis, and ClamAV are not published to the host; the API binds only to host loopback. Uploads and database data use named volumes.
5. Check `http://127.0.0.1:8000/health`, `/ready`, and `/docs`.

### MySQL integration tests

The suite requires `MYSQL_TEST_DATABASE_URL` explicitly and refuses to derive MySQL credentials from the application `DATABASE_URL`. Configure it through a protected local environment or secret manager using the dedicated `hidden_scroll_tester` account and database `hidden_scroll_test` (URL-encode special characters in the password). Before any connection, the suite checks the parsed driver, account, and exact database name; it then verifies the existing migration revision and schema. If the variable is absent, the MySQL suite is not runnable. Never substitute production credentials or database names.

```sh
python -m pytest -q tests/test_mysql_integration.py
```

To migrate the isolated MySQL test database, set `MYSQL_TEST_DATABASE_URL` in the protected shell environment to a migration-capable connection for the test-only MySQL service at `127.0.0.1:3308`, database `hidden_scroll_test`. Do not use the runtime/test account if its grants lack schema DDL permissions. Then run:

```sh
ALEMBIC_TARGET=mysql-test .venv/bin/python -m alembic -c alembic.ini upgrade head
```

This explicit target mode requires `mysql+pymysql`, the exact database name `hidden_scroll_test`, and loopback port `3308`; it fails without the test URL and never falls back to `DATABASE_URL`. Set `MYSQL_TEST_DATABASE_URL` back to the restricted test account before running the integration suite. Normal migrations continue to use `DATABASE_URL`. Neither mode runs automatically at application startup.

The compose stack is development-only. Its API process has no reload mode. Local database setup is disposable; never point it at production.

## Live local Redis and ClamAV verification

The regular API tests use scanner and Redis fakes. For real local service checks, run the opt-in `tests/test_live_infrastructure.py` from a temporary working directory with no `.env` file. It refuses non-SQLite application databases, non-loopback Redis/ClamAV hosts, and non-local storage. It uses temporary SQLite fixtures, random synthetic accounts, a private pytest storage directory, unique Redis keys, harmless text, and only the standard EICAR test string. It never contacts MySQL or S3.

On macOS, start the local development services when they are not already running:

```sh
brew services start redis
redis-cli -h 127.0.0.1 -p 6379 ping
```

Run ClamAV in a separate terminal using the configured file:

```sh
/opt/homebrew/sbin/clamd --foreground --config-file=/opt/homebrew/etc/clamav/clamd.conf
```

Stop only services you started for this local check: `brew services stop redis` for Redis, and Ctrl-C in the foreground `clamd` terminal. Do not stop a shared service used by other work.

The integration command below creates its own empty working directory, database, and storage path. The generated signing key is temporary and is not printed. It changes directory before Python imports application configuration, so the project `.env` is not loaded.

```sh
PROJECT_ROOT="$(pwd -P)"
RUN_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/stage21-live.XXXXXX")"
cd "$RUN_ROOT"
export PYTHONPATH="$PROJECT_ROOT"
export PYTHONDONTWRITEBYTECODE=1
export STAGE21_LIVE_INFRA=1
export ENVIRONMENT=development
export DATABASE_URL="sqlite:///$RUN_ROOT/app.sqlite3"
export SECRET_KEY="$("$PROJECT_ROOT/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(48))')"
export REDIS_URL=redis://127.0.0.1:6379/0
export MALWARE_SCANNER=clamav
export CLAMAV_HOST=127.0.0.1
export CLAMAV_PORT=3310
export UPLOAD_STORAGE_BACKEND=local
export UPLOAD_STORAGE_PATH="$RUN_ROOT/private"
"$PROJECT_ROOT/.venv/bin/python" -m pytest -q -p no:cacheprovider \
  --basetemp "$RUN_ROOT/pytest" "$PROJECT_ROOT/tests/test_live_infrastructure.py"
```

The tests verify atomic Redis counters in separate Python processes, account/IP/user buckets, `Retry-After`, Redis outage/recovery, clean upload/download authorization, EICAR rejection, scanner connection failure, and inaccessible non-clean files. They delete only keys derived from their random fixture identities. Remove only the directory printed by `mktemp` after reviewing that it is the temporary Stage 2.1 run directory.

To inspect/update the configured signature set, use the installed `freshclam` configuration and then inspect the database metadata:

```sh
/opt/homebrew/bin/freshclam --config-file=/opt/homebrew/etc/clamav/freshclam.conf
/opt/homebrew/bin/sigtool --info /opt/homebrew/var/lib/clamav/daily.cvd
```

On the verified Homebrew setup, FreshClam printed `ERROR: NULL X509 store` during a disposable signed database download, but completed with exit code 0, verified the detached `ClamAV_datafiles_release` signature, and passed the database test. The local binary links Apple's system `libcurl` (SecureTransport) and Homebrew OpenSSL. A temporary local HTTPS test with an untrusted self-signed certificate was rejected by FreshClam before any HTTP request reached the test server, demonstrating that TLS peer verification is active for that build. The warning originates from ClamAV's optional OpenSSL certificate-store callback receiving a null store with this TLS backend combination; it is tracked upstream/Homebrew and has no supported FreshClam configuration switch to fix it. Keep TLS verification enabled and monitor successful database updates/signature validation; do not use insecure HTTP or suppress the warning.

## Alembic workflow

The initial revision `0001_baseline` creates the original pre-hardening schema for a **fresh empty database**. It must not be run with `upgrade` against an existing installation. The `0002_hardening` revision adds scan state, DECIMAL columns, range checks, and query-backed indexes.

Fresh disposable database:

```sh
DATABASE_URL='sqlite:////private/tmp/hidden-scroll-migration.sqlite' alembic upgrade head
DATABASE_URL='sqlite:////private/tmp/hidden-scroll-migration.sqlite' alembic current
DATABASE_URL='sqlite:////private/tmp/hidden-scroll-migration.sqlite' alembic downgrade 0001_baseline
DATABASE_URL='sqlite:////private/tmp/hidden-scroll-migration.sqlite' alembic upgrade head
```

Existing database adoption:

1. Produce a consistent database backup and upload-storage snapshot, and rehearse on a restored staging copy.
2. Run the read-only equivalence check with a read-only connection: `python -m app.migration_adoption`. It compares tables, columns/types/nullability, primary and foreign keys, unique constraints, and baseline indexes against `migrations/baseline_schema.json`. If it reports any mismatch, stop and create/review a baseline matching the actual deployed schema; do not stamp.
3. After a DBA reviews the successful check and backup, manually record the baseline with `alembic stamp 0001_baseline`. This changes only `alembic_version`.
4. Run `alembic upgrade head` with a migration principal in a maintenance window. The revision preflights score ranges and scale before DDL. It aborts on values requiring review. Review migration SQL and MySQL DDL behavior against a staging restore first.
5. Confirm `alembic current`, schema types, constraints, indexes, the standard rubric, and app readiness before opening traffic.

Generate/review future migrations with `alembic revision --autogenerate -m 'description'`, inspect every generated operation, then test both `alembic upgrade head` and `alembic downgrade <revision>` on disposable SQLite and MySQL schemas. Do not run Alembic from application startup. The current launcher requires revision `0008_studio_evaluations`.

The score migration preflights `RubricCriterion.weight`, `CriterionScore.score`, `Evaluation.total_weighted_score`, and `LeaderboardEntry.weighted_score` for NULLs, out-of-range values, and meaningful excess precision. It rounds only binary floating-point noise within tolerance, verifies the four standard weights total `1.0000`, then uses `DECIMAL(5,4)` weights and `DECIMAL(4,2)` scores/totals. It does not change ranking rules. The migration does not create a rubric on a fresh schema; explicitly provision the default rubric with `ENVIRONMENT=production python -m app.seed_rubric` when the table is empty. The command refuses to modify an existing rubric.

Rollback restores the application release first. `0002_hardening` has a downgrade, but any rollback after writes to new state/precision should be rehearsed and compared against a backup; restore the pre-migration database backup for a guaranteed return to the exact prior data representation. Keep the previous upload storage snapshot until the rollback window expires.

## UTC timestamp adoption

All current application timestamp writes use timezone-aware UTC values. The MySQL driver stores UTC-naive `DATETIME`; the application attaches UTC on read and emits `Z` in JSON. No timestamp values are rewritten by Alembic. Before interpreting historical rows as UTC, compare their provenance with application logs, old writers, imports, and operational timezone settings. If any writer stored local time, isolate and manually review those rows before planning a separate data migration; do not bulk-shift timestamps based only on the model declaration.

## Legacy upload scan and storage operations

Old uploads remain in place. Their scan status is NULL after the schema migration, so authenticated downloads fail closed until they are rescanned. Configure the same private storage location and a healthy ClamAV service, then:

```sh
ENVIRONMENT=production python -m app.rescan_uploads
ENVIRONMENT=production python -m app.rescan_uploads --apply
```

The first command is a read-only scan report; the second records scan states only and does not delete or move files. Review infected, failed, and missing counts before enabling downloads. Files remain private and infected/unscanned items are never served. Back up object versions or the persistent upload volume; use lifecycle retention only after a reviewed retention policy.

For S3 deployments, the bucket must have public access blocked and versioning/encryption/retention configured. Grant the app role only object read/write/delete and bucket-head permissions for its configured prefix. Do not give the app public ACL or bucket-policy permissions. Local storage requires a persistent shared volume if more than one application instance can serve uploads.

## Docker production

The Dockerfile uses a slim Python image, installs runtime-only requirements, copies only app/migration assets, and runs as UID/GID 10001. `.dockerignore` excludes secrets, test files, virtual environments, caches, local databases, and uploads. Compose is a local development stack; production should use managed MySQL, Redis, private object storage or shared persistent storage, ClamAV, TLS ingress, and a secret manager.

Build and inspect the image before publishing:

```sh
docker build -t hidden-scroll-api:<release> .
docker run --rm --env-file <protected-runtime-env-file> hidden-scroll-api:<release>
```

For production, run reviewed migrations as a separate one-off job, then start the service with `python -m app.production` (the image default). It binds port 8000, disables reload, and currently uses one Uvicorn worker per container. Scale horizontally only after Redis and upload storage are shared. Set `FORWARDED_ALLOW_IPS` at the ingress/runtime to only trusted proxy addresses; the app never trusts arbitrary `X-Forwarded-For` values itself. Set ingress request-body limits (at least the 15 MiB file maximum plus multipart overhead), TLS, timeouts, and connection limits.

## Backups, restore, rollout, and rollback

- Before a migration, take a consistent MySQL backup with a protected client option file, for example `mysqldump --defaults-extra-file=<protected-client.cnf> --single-transaction --routines --triggers <database> > <dated-backup.sql>`. Keep credentials out of command arguments and shell history.
- Snapshot/version the upload bucket or volume at the same rollout point. A database backup without its referenced files is incomplete.
- Test restore into an isolated database and object prefix before the production window. Verify row counts, constraints, latest Alembic revision, rubric, and downloads.
- Apply the migration once through a separate principal/job. Keep runtime DB permissions narrower than migration permissions.
- If health/readiness fails after release, route traffic to the previous application image. Downgrade only if the tested reverse migration preserves post-upgrade data; otherwise restore the database and matching upload snapshot. Do not restore over production until the incident commander/DBA confirms the recovery point.
- Validate `/health`, `/ready`, `/docs`, authentication, upload scanning, authorized downloads, and the published leaderboard after rollout.

## Known limits and deployment gates

- Current FastAPI pin is `0.166.0`, which is above the fixed `0.163.2` release for GHSA-f56c-v883-vx8r. This audit ran `python -m pytest -q tests/test_api.py tests/test_migrations.py` in a temporary working directory with SQLite: 109 passed, 3 deprecation warnings. `pip check` passed. `pip-audit -r requirements.txt` and `pip-audit -r requirements-dev.txt` both reported no known vulnerabilities, including their resolved transitive dependencies. The image `mission02-hidden-scroll:fastapi-0.166.0` built successfully. A disposable SQLite smoke container returned successful `/health`, `/ready`, and `/openapi.json` responses and stopped cleanly; it used no named volumes or shared infrastructure.
- Operator-reported isolated results remain MySQL integration 10 passed against `hidden_scroll_test` after revisions `0001_baseline` and `0002_hardening`, Redis/ClamAV live integration 3 passed, MinIO adapter 2 passed, MinIO API integration 2 passed, and API/migration 109 passed with 2 skipped in that run. These results were not rerun in this focused sprint. The live MinIO runner requires shell-only test credentials and was not executed here.
- Earlier live Redis verification covered shared counters across separate Uvicorn processes, worker restart, and expiry. Earlier live ClamAV verification covered clean and EICAR uploads and connection failure. The scanner now applies a single deadline across its ClamAV socket operations; focused simulated deadline and fail-closed tests passed in this sprint. A deliberately induced timeout against the real daemon remains unverified.
- The operator reports the isolated MySQL test container is healthy and that app-container recreation preserved the upload volume. This audit separately verified startup, health/readiness, OpenAPI, and graceful stop for a disposable SQLite container without persistent volumes. Full Compose dependency recovery and production cluster behavior remain unverified.
- Docker image build succeeded after the Docker daemon became accessible through the approved local Docker access path. The first two builds failed on PyPI read timeouts; the Dockerfile install command now uses a 120-second pip timeout and five retries, and the subsequent build completed. No Compose services or named volumes were changed in this verification.
- S3-compatible storage has adapter/API tests and operator-reported MinIO results; those live integration modules were not rerun in this focused sprint. Production bucket privacy, encryption, IAM policy, and production TLS ingress remain environment-specific verification requirements.
- Production schema equivalence, historic timestamp provenance, score preflight, backup/restore, and legacy upload rescan review require an operator/DBA to assess a consistent staging restore. No production database was used for the reported test migrations; the explicit test migration mode accepts only the local `hidden_scroll_test` endpoint. Production adoption still requires separate approval and evidence.
- A database administrator must verify that only approved database principals remain and that the runtime account has least-privilege grants.
- Before public release, attach evidence from an approved staging environment for (1) schema equivalence and a restored backup/restore rehearsal, (2) private bucket public-access block, encryption, versioning/retention, and prefix-scoped IAM, and (3) ingress TLS/trusted proxy, network policy, secret delivery, resource limits, and rollback rehearsal. No production endpoint or credential was used by this audit.
- No Pydantic class-based `Config` usage was found in application schemas; they use Pydantic v2 `ConfigDict`.
- The three warnings in the latest API/migration run are deprecations: Starlette recommends moving its `TestClient` from `httpx` to `httpx2`, Starlette uses the deprecated AnyIO `BlockingPortal` alias, and Passlib imports Python's deprecated `crypt` module. They do not fail Python 3.12 tests. Review these during planned compatibility work; no unrelated runtime packages were upgraded for this security fix.
- ClamAV scanning is synchronous. For higher throughput or slower engines, plan a durable asynchronous queue while retaining pending-state download denial.
- Legacy documents must be rescanned before downloads are enabled after migration. Review the dry-run rescan report before any operator-approved apply run.
# Migration-managed startup

Persistent MySQL databases must be initialized and upgraded by a separate,
reviewed Alembic deployment operation. Application startup never creates
tables in MySQL. Startup and readiness check the required revision and schema
before accepting traffic. An unversioned or mixed schema requires a backup
and explicit reconciliation before adoption. Do not stamp an unverified schema.

For a new empty database, use a migration principal scoped to that database
to run `alembic upgrade head`, then verify `alembic current`. Provision the
legacy rubric explicitly when required with the reviewed rubric seed command.
The application principal should have only the data privileges it needs.
Back up and rehearse upgrades before deploying them.

Disposable SQLite tests initialize their own engines. For an explicitly
disposable SQLite development instance only, set `SQLITE_AUTO_CREATE=1` to
enable startup initialization and idempotent legacy rubric seeding. This flag
never enables automatic MySQL DDL.

During a controlled cutover, set a random `STUDIO_MAINTENANCE_TOKEN` in the
backend environment to block application routes. Health and readiness remain
available. Operator smoke requests may include the token in the
`X-Maintenance-Token` header alongside normal authentication. Remove the token
and recreate the backend only after validation. Keep the token in protected
configuration and out of logs.

### Optional Studio email and AI services

The Compose app passes through optional settings from the environment or the
file supplied with `--env-file`. For email verification, configure
`SMTP_HOST`, `SMTP_PORT`, `EMAIL_FROM`, and `PUBLIC_APP_URL` (the frontend URL,
for example `http://localhost:5174` for local development). Set
`SMTP_USERNAME` and `SMTP_PASSWORD` together if the server requires them;
`SMTP_STARTTLS` controls STARTTLS. Use HTTPS for the public URL in production.
Recreate only the app after changing its environment. Without delivery
configuration, verification requests return an unavailable error; invitations
still require a verified email.

AI evaluation requires an approved provider policy and
`STUDIO_AI_PROVIDER`, `STUDIO_AI_MODEL`, `STUDIO_AI_API_KEY`, and
`STUDIO_AI_BASE_URL`. The current adapter name is `openai_compatible`; use an
approved HTTPS endpoint in production. `STUDIO_AI_TIMEOUT_SECONDS` is optional.
Keep credentials in protected environment configuration, never in frontend
variables. Without configuration, evaluation requests return an explicit error.

