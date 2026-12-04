# STATUS — Project Progress

**Current Milestone:** Release Candidate Hardening & Readiness Completion (built on green CI #43 commit `9c3b212c288dc349238c21fd8c6572e15d701a9f`)  
**Status:** Release candidate hardening, Settings/RBAC/password-rotation UX parity, cloud staging/production environment templates, and full operational/security/user/commercial documentation are complete in the workspace. Live GitHub Actions CI re-verification of the latest workspace diff, live Docker Compose E2E execution (`run-compose-e2e.sh`), and external cloud TLS/secret/backup provisioning remain **pending** outside this container; **live external customer production deployment remains NOT AUTHORIZED**.

---

## Completed Work Across Release Candidate Hardening

1. **Configuration & Infrastructure Security Hardening (`backend/app/core/config.py`, `deploy/env.staging.example`, `deploy/env.production.example`)**
   - Closed placeholder-secret bypasses by normalizing away hyphens/underscores/spaces in `staging`/`production` to reject sample values (`-change-me`, `local-compose-*`, `local-minio-*`, `minioadmin`, `replace-with-*`, `postgres`, `password`, `secret`).
   - Rejected broad `TRUSTED_PROXIES` CIDRs (`prefixlen < 16`, `192.168.0.0/16`, IPv6 `prefixlen < 32`) in `staging`/`production` while retaining fail-closed empty list `[]` default.
   - Rejected `S3_SERVER_SIDE_ENCRYPTION=none` when `DOCUMENT_STORAGE_BACKEND=s3` in `production`.
   - Added non-dotfile cloud environment templates (`deploy/env.staging.example`, `deploy/env.production.example`) alongside `deploy/.env.compose.example` (noting `deploy/.env.compose.example` was still absent on remote `9c3b212d` and requires explicit sync/commit).

2. **Authenticated Password Rotation & Operational Maintenance Tooling (`backend/app/schemas/auth.py`, `backend/app/services/auth_service.py`, `backend/app/services/rate_limit_service.py`, `backend/app/api/v1/auth.py`, `backend/app/maintenance.py`)**
   - Added `POST /api/v1/auth/change-password` (`ChangePasswordRequest` / `ChangePasswordResponse`) with Argon2id verification, 12+ non-whitespace char rule, distinct-password enforcement, CSRF + `change_password` PostgreSQL rate limiting, sibling `UserSession` revocation (`PASSWORD_CHANGED`), current cookie rotation, and `auth.password_changed` org-scoped audit trail.
   - Added zero-schema-change CLI commands `python -m app.maintenance prune-expired-auth-state` (safe `dry_run` default, `--apply` cleanup) and `ops-health-summary` (pure JSON health/outbox/session diagnostic).

3. **Frontend UX, Validation & Reconciliation Alignment (`src/services/apiClient.ts`, `src/services/invoiceService.ts`, `src/services/apiMappers.ts`, `src/state/WorkspaceContext.tsx`, `src/components/invoices/DocumentPreview.tsx`, `src/pages/{InvoicesPage,ReviewCentrePage,SuppliersPage,SettingsPage}.tsx`, `tests/{apiClient,services}.test.ts`)**
   - Aligned `computeArithmeticCheck` with backend `Decimal` GST reconciliation (`cessAmount`, `freightAmount`, `otherChargesAmount`, `POST_TAX_COMMERCIAL` discount, `roundOffAmount`, and workspace `roundingTolerance`) and wired `#page=N` fragment navigation into multi-page PDF previews.
   - Required non-blank `Supplier Name *` + non-negative bounds + complete state reset + `Escape`-key handling in `InvoicesPage` manual invoice modal; fixed `ConfirmDialog` save error handling (`.catch(...)`), `Escape`/backdrop dismissal, and non-negative field bounds in `ReviewCentrePage`; added Indian GSTIN regex validation and `Escape`/backdrop dismissal in `SuppliersPage`.
   - Fixed `SettingsPage` rounding tolerance validation (`0.00–10.00 INR`) and GSTIN/PAN validation, added **Account Security & Sessions** and **Workspace Team & Roles** (`membersBusy` lock + `ConfirmDialog` confirmation before member removal), and expanded `tests/apiClient.test.ts` & `tests/services.test.ts` (27/27 unit tests).

4. **Documentation, Ops Runbooks & Commercial / Regulatory Gates (`docs/*.md`, `README.md`)**
   - Authored/updated `docs/CONFIGURATION.md`, `docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`, `docs/SECURITY.md`, `docs/USER_AND_ADMIN_GUIDE.md` (fixed `WORKSPACE_ADMIN`-only delete matrix), `docs/COMMERCIAL_READINESS.md` (added India DPDP Act 2023, 8-year GST retention, ICAI accountability boundaries, and target Pilot SLA framework), `docs/RELEASE_CHECKLIST.md`, `README.md`, `docs/API_CONTRACT.md`, `docs/ARCHITECTURE.md`, `docs/TESTING.md`, `docs/STATUS.md`, and `docs/NEXT_TASK.md`.

---

## Baseline History on `main` (`05ef8b25` → `9c3b212c288d`)

- **CI #43 (`9c3b212c288dc349238c21fd8c6572e15d701a9f`):** `PASS` — Both `Frontend Lint, Test & Build (Node 22)` and `Backend Compilation, Pytest & PostgreSQL 16 Migrations` green (`alembic upgrade head`, `pytest -v -ra`, logging/E2E fixes merged). Note: `deploy/.env.compose.example` was skipped during AI Studio sync onto `9c3b212d` despite `!.env.compose.example` in `.gitignore`.
- **CI #38 (`05ef8b257c56422dd3df16e5ed98e950ce781587`):** `PASS` — Task 002.9 Batch 2 baseline.

---

## Verification & Readiness Boundary

- **Executed Locally (AI Studio Container):** `npm audit --omit=dev` (`0` vulnerabilities), `npm run lint`, `npm test` (`27/27`), `npm run build`, `VITE_DEMO_MODE=true npm run build` hard failure guard, `python3 -m compileall backend deploy/integration`, Python AST parse check across all Python files, and `verify_stack.py --help`.
- **NOT EXECUTED Locally (BLOCKED in Container):** `pytest` backend suite (`fastapi`/`sqlalchemy`/`pydantic`/`pytest` not installed), live PostgreSQL 16 `alembic upgrade head`, Docker Compose live-stack execution (`docker`, `postgres`, `clamd`, `minio` unavailable), and direct `git push` (`.git` directory and GitHub push token absent from container).
