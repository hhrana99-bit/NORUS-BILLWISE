# NORUS BILLWISE

**Company:** NORUS AI  
**Product:** NORUS BILLWISE  
**Tagline:** *Beyond the World.*  
**Stage:** Release Candidate Hardening Complete on Workspace (against remote `main` `9c3b212c288d` / CI #43 PASS)

NORUS BILLWISE is a Supplier Invoice Document Staging, India GST Reconciliation, and Human Verification Workspace built for Chartered Accountants, accounting firms, bookkeeping professionals, and business finance teams (initial target market: India; designed for global expansion).

---

## Current Implemented Scope

- **Frontend SPA (`src/`):** React 19 + TypeScript + Vite SPA wired directly to the FastAPI `/api/v1` backend via a centralized cookie + CSRF client (`src/services/apiClient.ts`, `src/services/apiMappers.ts`), `AuthScreen` (sign in + pilot-token registration), `WorkspaceContext`, Dashboard, Invoices register, split-screen Review Centre (manual GST verification, mismatch safety gate, advisory duplicate checks, per-field review flags, immutable review history), Suppliers directory, Reports (KPIs, trend analytics, exceptions queue, server CSV export), and Settings (GST entity/tolerance `0.00..10.00 INR`, password rotation, `Sign Out All Devices`, and `WORKSPACE_ADMIN` team role/status management). Supports opt-in read-only **Temporary Demo Mode** (`VITE_DEMO_MODE="true"`, default `"false"`) in development only — production builds (`npm run build`) fail hard if `VITE_DEMO_MODE="true"`.
- **Backend Foundation (`backend/`):** Portable Python FastAPI + PostgreSQL 16+ service implementing:
  - SQLAlchemy 2.0 ORM models (19 tables) and Alembic migrations (`0001_initial_foundation` → `0005_pilot_invitations`)
  - Argon2id password hashing, `HttpOnly`/`SameSite=Lax` JWT access + rotating SHA-256 refresh cookies, `POST /api/v1/auth/change-password` (sibling session revocation + cookie rotation), `Origin`/`Referer` + double-submit CSRF checks, PostgreSQL multi-worker rate limiting, and `REGISTRATION_MODE` (`invite_only` by default in `staging`/`production`) enforced via single-use SHA-256 hashed email-bound `pilot_invitations`
  - Startup fail-closed config guards rejecting sample/hyphenated placeholder secrets (`-change-me`, `local-minio-*`, `minioadmin`), broad `TRUSTED_PROXIES` CIDRs in `staging`/`production`, and `S3_SERVER_SIDE_ENCRYPTION=none` in `production`
  - Pluggable private `DocumentStorage` (`LocalFilesystemStorage` + `S3DocumentStorage` for S3/MinIO with SSE), synchronous `ClamAVDocumentScanner` (`zINSTREAM`), `CLEAN`-only delivery with `Content-Security-Policy: sandbox` on inline PDFs, durable `document_deletion_outbox` with `FOR UPDATE SKIP LOCKED` worker (`python -m app.maintenance run-deletion-worker`), and safe orphan reconciliation (`dry_run` default)
  - Hardened PostgreSQL connection pooling & statement timeouts, `DB_SSL_MODE` validation, structured redacted JSON logging (`requestId` correlation, suppressed tracebacks in `staging`/`production`), `/api/v1/ready`, and maintenance CLI commands (`ops-health-summary`, `prune-expired-auth-state`, `deletion-status`, `reconcile-storage`, `*-pilot-invite`)
  - Suppliers Master API, fixed-point `Decimal` GST reconciliation, mandatory human review & immutable `review_actions` / `audit_events`, and formula-safe streaming CSV export
- **Container & Deployment Templates (`backend/Dockerfile`, `Dockerfile.frontend`, `deploy/nginx/`, `docker-compose.yml`, `deploy/.env.compose.example`, `deploy/env.staging.example`, `deploy/env.production.example`):** Non-root multi-stage backend & Nginx SPA containers plus isolated local/staging Compose topology (`PostgreSQL 16`, `ClamAV`, private `MinIO`, `migrate`, `backend`, `worker`, `Nginx`).
- **Not Implemented Yet (Track 005+):** Live automated OCR / AI field extraction, automated PostgreSQL PITR backups, email verification / forgot-password email delivery, billing/quota enforcement, and cloud TLS/secrets provisioning.

---

## Documentation Index

- `docs/CONFIGURATION.md` — Environment variable reference, fail-closed validation rules, and Compose vs cloud templates
- `docs/OPERATIONS_AND_BACKUP_RUNBOOK.md` — CLI operations, PostgreSQL backups & restore drill SOP, S3 lifecycle, ClamAV response, alerting
- `docs/SECURITY.md` — Threat model, implemented controls matrix, and external production prerequisites
- `docs/USER_AND_ADMIN_GUIDE.md` — Firm onboarding, RBAC matrix, GST verification workflow, CSV export, and account security
- `docs/COMMERCIAL_READINESS.md` — ICP positioning, billing boundary, and counsel-review legal/Privacy/DPA baselines
- `docs/RELEASE_CHECKLIST.md` — Release Candidate Gates A–G
- `docs/ARCHITECTURE.md`, `docs/API_CONTRACT.md`, `docs/DATABASE_SCHEMA.md`, `docs/TESTING.md`, `docs/STATUS.md`, `docs/NEXT_TASK.md`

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

> **TLS Termination Boundary:** `docker-compose.yml` binds HTTP on `127.0.0.1:8080` for local/staging integration only. Real staging/production deployments must place a TLS 1.2+ terminator in front of Nginx using `deploy/env.staging.example` / `deploy/env.production.example` with managed secret injection.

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

Operational CLI commands:

```bash
python -m app.maintenance ops-health-summary
python -m app.maintenance prune-expired-auth-state --retention-days 30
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

- **Release Candidate Only — Production NOT Authorized Yet:** Cloud TLS termination, managed secret injection, automated PostgreSQL backups/PITR drills, monitoring/alerting, transactional email verification/reset, and live CI + Docker Compose E2E verification of the final release-candidate commit are still required before real customer data is permitted.
- **No OCR or Automated AI Extraction Yet:** Accounting fields are entered or updated manually against uploaded scanned documents.
- **Confidentiality warning:** **Never upload real confidential client or supplier invoices into local/staging integration stacks.** Use synthetic test files only.

