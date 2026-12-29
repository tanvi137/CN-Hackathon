# Vercel API deployment

The frontend remains in its existing Vercel project. Build a separate API
bundle from the repository root with

```sh
python3 scripts/build_vercel_api_bundle.py /tmp/project-studio-vercel-api
```

The destination must not exist. Link the generated directory to a **separate**
Vercel project for the API. The Python runtime detects the FastAPI ASGI
entry point. Configure the API project's environment variables before deploying.

Production still requires a reachable migrated MySQL database, TLS Redis,
a private ClamAV endpoint, and durable private upload storage. Use S3 storage
on Vercel functions. Configure the production secret key, token lifetime,
exact HTTPS CORS origins, and public app URL. See `RAILWAY.md` for the
application's variable requirements and migration procedure. Railway private
hostnames are not reachable from Vercel without appropriate networking.
Keep all credentials in the deployment's secret settings.

Verify the API's `/ready`, login, rate limiting and scanned uploads on a
preview deployment before changing the frontend's `VITE_API_BASE_URL`.
The production launcher checks remain enabled. The bundle does not provision
services or migrate existing data. Preserve the working backend until the
new deployment has passed verification.

For a remote MySQL-compatible database, set `DB_TLS_VERIFY=true` to
verify the server certificate and hostname using the system trust store.
This applies to the API and Alembic online migrations. The default is false
for existing local deployments. Test schema and migration compatibility
against the chosen database before moving data.
