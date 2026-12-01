# NORUS BILLWISE

**Company:** NORUS AI  
**Product:** NORUS BILLWISE  
**Tagline:** *Beyond the World.*  
**Stage:** Task 004 Complete — Production Infrastructure Foundation, Pilot Access Gate & Live Integration Suite (on `05ef8b25` baseline)

NORUS BILLWISE is a Supplier Invoice Document Staging, India GST Reconciliation, and Human Verification Workspace built for Chartered Accountants, accounting firms, bookkeeping professionals, and business finance teams (initial target market: India; designed for global expansion).

---

## Current Implemented Scope

- **Frontend SPA (`src/`):** React 19 + TypeScript + Vite SPA wired directly to the FastAPI `/api/v1` backend via a centralized cookie + CSRF client (`src/services/apiClient.ts`, `src/services/apiMappers.ts`), `AuthScreen` (sign in + pilot-token registration), `WorkspaceContext`, Dashboard, Invoices register, split-screen Review Centre (manual GST verification, mismatch safety gate, advisory duplicate checks, per-field review flags, immutable review history), Suppliers directory, Reports (KPIs, trend analytics, exceptions queue, server CSV export), and Settings. Supports opt-in read-only **Temporary Demo Mode** (`VITE_DEMO_MODE="true"`, default `"false"`) in development only — production builds (`npm run build`) fail hard if `VITE_DEMO_MODE="true"`.
- **Backend Foundation (`backend/`):** Portable Python FastAPI + PostgreSQL 16+ service implementing:
  - SQLAlchemy 2.0 ORM models (19 tables) and Alembic migrations (`0001_initial_foundation` → `0005_pilot_invitations`)
  - Argon2id password hashing, `HttpOnly`/`SameSite=Lax` JWT access + rotating SHA-256 refresh cookies, `Origin`/`Referer` + double-submit CSRF checks, PostgreSQL multi-worker auth & document rate limiting, and `REGISTRATION_MODE` (`invite_only` by default in `staging`/`production`) enforced via single-use SHA-256 hashed email-bound `pilot_invitations`
  - Pluggable private `DocumentStorage` (`LocalFilesystemStorage` + `S3DocumentStorage` for S3/MinIO with SSE), synchronous `ClamAVDocumentScanner` (`zINSTREAM`), `CLEAN`-only delivery with `Content-Security-Policy: sandbox` on inline PDFs, durable `document_deletion_outbox` with `FOR UPDATE SKIP LOCKED` worker (`python -m app.maintenance run-deletion-worker`), and safe orphan reconciliation (`dry_run` default)
  - Hardened PostgreSQL connection pooling & statement timeouts, `DB_SSL_MODE` validation, structured redacted JSON logging (`requestId` correlation, suppressed tracebacks in `staging`/`production`), and `/api/v1/ready` checking PostgreSQL + ClamAV `zPING` + storage accessibility without leaking secrets or writing test objects
  - Suppliers Master API, fixed-point `Decimal` GST reconciliation, mandatory human review & immutable `review_actions` / `audit_events`, and formula-safe streaming CSV export
- **Container & Reverse Proxy Foundation (`backend/Dockerfile`, `Dockerfile.frontend`, `deploy/nginx/`, `docker-compose.yml`):** Non-root multi-stage backend & Nginx SPA containers plus an isolated staging/local Docker Compose topology (`PostgreSQL 16`, `ClamAV`, private `MinIO`, `migrate`, `backend`, deletion `worker`, and `Nginx` proxy).
- **Not Implemented Yet:** Live automated OCR / AI field extraction, automated PostgreSQL PITR backups, email verification/password reset delivery, and production TLS/cloud secrets provisioning.

---

## Tech Stack

- **Frontend:** React 19, TypeScript (strict mode), Vite 8, Tailwind CSS v4 (`@tailwindcss/vite`), Lucide React, Nginx 1.27 Alpine
- **Backend:** Python 3.12+, FastAPI, Pydantic v2 (`pydantic-settings`), SQLAlchemy 2.0, Alembic, PostgreSQL 16+ (`psycopg`), `argon2-cffi`, `PyJWT`, `boto3`, ClamAV (`clamd`), `pytest`

---

## Local Setup & Staging Integration Stack

### Staging / Local Docker Compose Integration Stack (Non-Production)

```bash
cp deploy/.env.compose.example deploy/.env.compose
# Review/replace sample passwords in deploy/.env.compose if shared
docker compose --env-file deploy/.env.compose up -d --build
```

Wait for `GET http://127.0.0.1:8080/api/v1/ready` to return `200`, or run the full isolated end-to-end synthetic check:

```bash
bash deploy/integration/run-compose-e2e.sh
```

> **TLS Termination Boundary:** `docker-compose.yml` binds HTTP on `127.0.0.1:8080` for local/staging integration only. Real staging/production deployments must place a TLS 1.2+ terminator in front of Nginx, configure `APP_ENV=staging|production`, `COOKIE_SECURE=true`, HTTPS `CORS_ORIGINS`, encrypted S3 (`AES256`/`aws:kms`), managed `DB_SSL_MODE=require|verify-full`, and set `NGINX_HSTS_DIRECTIVE`.

### Local Frontend & Backend Dev Processes

```bash
cp .env.example .env.local
npm ci && npm run dev
```

In `backend/`:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip && pip install -r requirements.txt
cp .env.example .env
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Manage single-use pilot invitations via CLI:

```bash
python -m app.maintenance create-pilot-invite --email partner@firm.in --organization-name "Deshmukh & Associates" --issued-by ops-admin
python -m app.maintenance list-pilot-invites
python -m app.maintenance revoke-pilot-invite --email partner@firm.in
```

---

## Testing & Verification Commands

### Frontend

```bash
npm run lint
npm test
npm run build
# Production guard check (must exit non-zero):
VITE_DEMO_MODE=true npm run build
```

### Backend

```bash
cd backend
export TEST_DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5432/norus_billwise_test"
export NORUS_ALLOW_DESTRUCTIVE_MIGRATION_TEST=1
export NORUS_REQUIRE_POSTGRES_TESTS=1
pytest -v -ra
```

---

## Important Limitations & Confidentiality Warning

- **Staging/Local Integration Foundation Only:** Task 004 establishes container, proxy, logging, readiness, and pilot-gate controls, but **does not authorize live customer production deployment** until TLS termination, cloud secret management, managed PostgreSQL backups/PITR drills, monitoring/alerting, and email recovery flows are provisioned.
- **No OCR or Automated AI Extraction Yet:** Accounting fields are entered or updated manually against uploaded scanned documents.
- **Confidentiality warning:** **Never upload real confidential client or supplier invoices into local/staging integration stacks.** Use synthetic test files only.
