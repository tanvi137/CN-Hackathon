# Railway deployment

Deploy the repository root as the API service. Railway reads `railway.json` to build the Dockerfile, start the guarded production launcher and check `/ready`. The API needs its dependencies configured before it can start.

## Services

In the same Railway project and environment, keep MySQL and add a Docker image service `clamav/clamav-debian:stable` named `clamav`. Keep both private. The scanner needs time to download signatures on first start and must accept TCP connections on port 3310 over Railway's private network. Persist its signature database at `/var/lib/clamav` if using a volume. Verify scanner logs and connectivity before relying on it.

Use a TLS Redis endpoint such as the existing Upstash TCP endpoint. The URL must start with `rediss://`; an HTTPS REST URL will not work.

## API variables

Set these in the CN-Hackathon service's Variables tab. Replace placeholders with real values privately.

| Variable | Value |
| --- | --- |
| ENVIRONMENT | production |
| DATABASE_URL | mysql+pymysql://USER:PASSWORD@MYSQL_PRIVATE_HOST:3306/DB_NAME |
| SECRET_KEY | A stable random secret of at least 32 characters |
| ACCESS_TOKEN_EXPIRE_MINUTES | 1440 |
| CORS_ORIGINS | https://project-studio-duonova.vercel.app |
| PUBLIC_APP_URL | https://project-studio-duonova.vercel.app |
| REDIS_URL | Your private Upstash `rediss://` TCP URL |
| MALWARE_SCANNER | clamav |
| CLAMAV_HOST | clamav.railway.internal |
| CLAMAV_PORT | 3310 |
| UPLOAD_STORAGE_BACKEND | s3 |
| S3_BUCKET | Your private bucket |
| S3_REGION | Your bucket region |

Supply the S3 provider credentials through Railway secrets if workload identity is unavailable. Alternatively use `UPLOAD_STORAGE_BACKEND=local` and mount a durable private volume at `/data/uploads` with `UPLOAD_STORAGE_PATH=/data/uploads`. Ensure the container user (UID 10001) can write there. Configure SMTP for email verification and recovery. Do not commit credentials or share them in screenshots.

Use Railway reference variables for database credentials where possible. Ensure the MySQL URL uses the `mysql+pymysql` driver and percent-encode special characters in credentials. The database must be reachable from the API service.

## Database initialization

Back up existing data before any schema change. For a new empty production database, run the reviewed Alembic migrations with a migration-capable account in Railway's private network, then provision the default rubric if empty:

```sh
python -m alembic -c alembic.ini upgrade head
python -m alembic -c alembic.ini current
python -m app.seed_rubric
```

Use production configuration for these commands. For an existing schema, verify its revision and follow DEPLOYMENT.md before upgrading. Do not stamp an unknown schema or automatically migrate on every restart. The runtime account should have only the required data permissions.

## Connect the frontend

1. Deploy the API and generate its public domain in Settings → Networking, targeting the app's listening port (normally 8000).
2. Confirm `https://YOUR-RAILWAY-DOMAIN/ready` returns HTTP 200 and `{"status":"ready"}`. Read deploy logs if startup or readiness fails.
3. Set `VITE_API_BASE_URL` in Vercel Production to the API's public HTTPS origin, then deploy the frontend again from the project root with `npx vercel --prod`.
4. Test admin login at the existing Vercel domain. Keep the old tunnel running until the Railway-backed login works. After that the frontend no longer needs the tunnel or your Mac.
