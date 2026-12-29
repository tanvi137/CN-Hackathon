# Project Studio 2.0 — The Hidden Scroll

Project Studio is a continuous academic project mentorship platform. Students develop versioned workspaces, submit private evidence, request advisory AI assessments and track personalized improvements. The Japanese-inspired interface retains the original Mission 02 cinematic identity.

## Features

- Student accounts, email verification, password recovery and project invitations
- Owner, Editor and Viewer project permissions
- Seven academic levels and structured project context
- Immutable finalized versions and private PDF, DOCX, TXT and Markdown documents
- Malware scanning, deterministic extraction and evidence locators
- Context-adaptive, versioned rubrics and optional provider-backed AI evaluation
- Personalized recommendations, improvement tasks and historical progress
- Read-only Admin oversight and access to historical hackathon records

AI assessments are advisory, not academic grades. Scanned PDFs require OCR, which is not currently supported. Invitations use copy-and-share links.

## Architecture

The React 19 / Vite frontend uses React Router, Tailwind CSS, GSAP, Motion and Lucide. FastAPI exposes authenticated APIs backed by SQLAlchemy and MySQL. Alembic manages persistent schemas. Redis provides shared rate limiting, ClamAV scans uploads, and private storage holds documents. SMTP delivers verification and reset links. The optional OpenAI-compatible AI adapter supports Gemini.

## Roles

- Student creates and owns projects.
- Owner manages collaborators and archives projects.
- Editor can edit project details and invite Viewers.
- Viewer has read-only access.
- Admin has read-only Studio oversight and access to legacy history.
- Historical Judge accounts and evaluations are preserved; Judge sign-in is disabled.

## Local setup

Install Python 3.12, Node.js and Docker Compose. Create a Python virtual environment and install requirements-dev.txt for local testing. In frontend, run `npm ci` then `npm run dev -- --port 5174`.

Copy .env.compose.example to .env.compose only if the latter does not exist. Set local secrets privately. Never commit environment files. Start the local stack with:

```sh
docker compose --env-file .env.compose up -d --build
```

The API is at http://localhost:8000, with /health, /ready and /docs. Use http://localhost:5174 for the frontend. Existing persistent databases must be backed up and migrated with an authorized migration account before starting the app. Do not run create_all against MySQL or delete volumes to resolve schema errors. See DEPLOYMENT.md for migration and production procedures.

To rebuild only the API:

```sh
docker compose --env-file .env.compose up -d --build --no-deps app
```

## Email and AI

Configure SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_STARTTLS=true, SMTP_USERNAME, SMTP_PASSWORD, EMAIL_FROM and PUBLIC_APP_URL in the protected Compose environment. Use a Google app password where supported. For local links use PUBLIC_APP_URL=http://localhost:5174. Production requires HTTPS and a reachable public origin.

For Gemini configure STUDIO_AI_PROVIDER=openai_compatible, STUDIO_AI_MODEL to an available approved model, STUDIO_AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/ and STUDIO_AI_API_KEY. Keep the key server-side. Review provider privacy, retention, region, quotas and billing before sending student content. Missing provider configuration produces an error, not a simulated assessment.

## Migrations and tests

Current migration head is `0011_student_password_reset`. Back up and verify the exact target before applying migrations with a DDL-capable migration account. Runtime accounts should retain limited privileges. The reset migration adds a token table and a session version; downgrade refuses to discard populated reset history or revocations.

```sh
ENVIRONMENT=test DATABASE_URL=sqlite:////private/tmp/studio-regression.sqlite python -m pytest -q --ignore=tests/test_mysql_integration.py --ignore=tests/test_minio_api_integration.py --ignore=tests/test_minio_integration.py --ignore=tests/test_live_infrastructure.py
cd frontend
npm test
npm run build
```

MySQL integration tests require an explicitly configured MYSQL_TEST_DATABASE_URL for the dedicated hidden_scroll_tester account at 127.0.0.1:3308/hidden_scroll_test, already migrated to head. Never use the application database for integration tests. See MINIO_TESTING.md for optional object-storage tests.

## Legacy history

The original hackathon teams, submissions, documents, Judge assignments, evaluations and rankings remain available through the read-only historical Admin area. Legacy data, migrations and uploaded files are preserved.

## Production considerations

Use HTTPS, a secret manager, restricted database accounts, private durable storage, backups and restore rehearsals, Redis over TLS and a maintained malware scanner. Configure trusted ingress, monitoring, SMTP delivery and provider privacy controls. Local Compose settings and localhost links are intended for development. Background email delivery is best-effort within the API process; use a durable delivery queue and monitoring for production.

## Mac demo with Cloudflare Quick Tunnel

Keep Docker Desktop running and start the local Compose services using the private environment files described above. Verify `http://127.0.0.1:8000/ready` before exposing the API.

Run `cloudflared tunnel --url http://127.0.0.1:8000 --no-autoupdate` in a terminal and keep it running. Set the Vercel Production `VITE_API_BASE_URL` to the generated HTTPS tunnel origin and redeploy the frontend. Verify the public `/ready` endpoint and login. Keep the Mac awake and connected.

Quick Tunnel addresses can change after a restart and have no uptime guarantee. Update the Vercel variable and redeploy whenever the address changes. Keep environment files and credentials private.
