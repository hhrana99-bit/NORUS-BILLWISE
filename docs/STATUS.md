# STATUS — Project Progress

**Current Milestone:** Task 007 Master Release Audit, E2E Schema Fix & Session-Revocation Safety (built on green CI #45 commit `6590cfb36b6a186562dab89b393caa128327306d`)
**Status:** Workspace hardening and Task 007 verification/bugfixes are implemented locally (`deploy/integration/verify_stack.py`, `deploy/integration/run-compose-e2e.sh`, `src/state/WorkspaceContext.tsx`, `src/pages/SettingsPage.tsx`, `src/pages/ReviewCentrePage.tsx`, `tests/apiClient.test.ts`, `deploy/.env.compose.example`, and documentation updates). Synchronizing the latest workspace delta to GitHub `main` (`6590cfb36b` -> next commit), remote CI verification on that commit, live Docker Compose E2E execution on a Docker host, and external cloud TLS/secret/backup provisioning remain **pending** outside this container; **live external customer production deployment remains NOT AUTHORIZED**.

---

## Completed Work Across Task 005 & Task 007

1. **Configuration, Infrastructure & Nginx Validation (`backend/app/core/config.py`, `deploy/env.staging.example`, `deploy/env.production.example`, `deploy/.env.compose.example`, `deploy/nginx/*`)**
   - Closed placeholder-secret bypasses by normalizing away hyphens/underscores/spaces in `staging`/`production` to reject sample values (`-change-me`, `local-compose-*`, `local-minio-*`, `minioadmin`, `replace-with-*`, `postgres`, `password`, `secret`).
   - Rejected broad `TRUSTED_PROXIES` CIDRs (`prefixlen < 16`, `192.168.0.0/16`, IPv6 `prefixlen < 32`) in `staging`/`production` while retaining fail-closed empty list `[]` default, and rejected `S3_SERVER_SIDE_ENCRYPTION=none` when `DOCUMENT_STORAGE_BACKEND=s3` in `production`.
   - Added non-dotfile cloud environment templates (`deploy/env.staging.example`, `deploy/env.production.example`) alongside `deploy/.env.compose.example` (note: `deploy/.env.compose.example` remains absent on remote `6590cfb36b` and must be committed alongside Task 007 changes).
   - Validated Nginx configuration syntax (`/usr/sbin/nginx -t`) across rendered plain-HTTP Compose and TLS `HSTS` profiles from `deploy/nginx/default.conf.template`.

2. **Live Compose E2E Script Repair & Security Coverage (`deploy/integration/verify_stack.py`, `deploy/integration/run-compose-e2e.sh`)**
   - Fixed `VerifyInvoiceRequest` payload key bug in `verify_stack.py` (`"reviewerNote"` -> `"confirmationNote"`) that otherwise failed with `422` against strict `ApiModel` (`extra="forbid"`).
   - Added bounded readiness failure exit + `docker compose ps`/`logs` diagnostics in `run-compose-e2e.sh`, plus live E2E assertions for invalid upload magic-byte rejection (`415`), missing CSRF header (`403`), cross-workspace isolation (`404`), verified-invoice immutability (`409 VERIFIED_INVOICE_LOCKED`), session `logout` invalidation (`401`), and `ops-health-summary` CLI readiness (`0`).

3. **Frontend Auth, Validation & Session Revocation Safety (`src/state/WorkspaceContext.tsx`, `src/pages/SettingsPage.tsx`, `src/pages/ReviewCentrePage.tsx`, `tests/apiClient.test.ts`)**
   - Fixed fail-closed `logoutAll` handling in `WorkspaceContext.tsx` and `SettingsPage.tsx` so failed `POST /api/v1/auth/logout-all` calls surface an actionable error alert and do **not** falsely sign out locally with `'Signed out from all active sessions.'`.
   - Fixed `ReviewCentrePage.tsx` `hasServerVariance` calculation so unsaved arithmetic corrections that bring totals into balance do not falsely carry stale server variance state into verification.
   - Aligned `computeArithmeticCheck` with backend `Decimal` GST reconciliation, `#page=N` PDF preview navigation, workspace membership `ConfirmDialog` + `membersBusy` locks, and unit test assertions in `tests/`.

4. **Documentation, Ops Runbooks & Commercial / Regulatory Gates (`docs/*.md`, `README.md`)**
   - Authored/updated `docs/CONFIGURATION.md`, `docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`, `docs/SECURITY.md`, `docs/USER_AND_ADMIN_GUIDE.md`, `docs/COMMERCIAL_READINESS.md`, `docs/RELEASE_CHECKLIST.md`, `README.md`, `docs/API_CONTRACT.md`, `docs/ARCHITECTURE.md`, `docs/TESTING.md`, `docs/STATUS.md`, and `docs/NEXT_TASK.md`.

---

## Baseline History on `main` (`05ef8b25` -> `6590cfb36b`)

- **CI #45 (`6590cfb36b6a186562dab89b393caa128327306d`):** `PASS` — Verified green remote baseline for Task 004.7A, Task 004.7B, and Task 005 changes (`npm audit --omit=dev`, frontend lint/test/build + demo-mode guard, PostgreSQL 16 `alembic upgrade head`, backend `pytest -v -ra`). Note: `deploy/.env.compose.example` was still omitted from `6590cfb36b` and is pending synchronization with the Task 007 diff.
- **CI #43 (`9c3b212c288dc349238c21fd8c6572e15d701a9f`):** `PASS` — Prior logging and CSV E2E baseline.
- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` — Task 002.9 Batch 2 baseline.

---

## Verification & Readiness Boundary

- **Executed Locally (AI Studio Container):** `npm ci`, `npm audit --omit=dev` (`0` vulnerabilities), `npm run lint`, `npm test`, `npm run build`, `VITE_DEMO_MODE=true npm run build` hard failure guard, `python3 -m compileall -q backend deploy/integration`, Python AST syntax validation across all `.py` files, `verify_stack.py --help`, and `/usr/sbin/nginx -t` on rendered Nginx templates.
- **NOT EXECUTED Locally (BLOCKED in Container):** `pytest` backend suite (`fastapi`/`sqlalchemy`/`pydantic`/`pytest` not installed), live PostgreSQL 16 `alembic upgrade head`, and live Docker Compose stack execution (`docker`, `postgres`, `clamd`, `minio` unavailable in container).
