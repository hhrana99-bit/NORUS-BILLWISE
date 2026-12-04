# TESTING — Verification & QA Checklist

## 1. Automated Frontend Checks

Run in project root:

```bash
npm ci
npm run lint
npm test
npm run build
```

- `npm ci`: Deterministic clean installation via `npm` using `package-lock.json`.
- `npm run lint`: Runs `tsc --noEmit` with `strict`, `noUnusedLocals`, `noUnusedParameters`, and `noFallthroughCasesInSwitch`.
- `npm test`: Runs `tsx --test tests/*.test.ts` (unit tests across `tests/services.test.ts`, `tests/apiClient.test.ts`, and `tests/demoMode.test.ts`), including arithmetic tolerance reconciliation (`cess`, `freight`, `otherCharges`, `POST_TAX_COMMERCIAL` discount, `roundOffAmount`), CSRF header injection on `changePassword`, `logoutAll`, and workspace memberships, fail-closed `executeLogoutAllFlow` session cleanup, plus `assertProductionDemoModeDisabled` checks whenever `VITE_DEMO_MODE="true"` in `production` builds.
- `npm run build`: Production Vite bundle build (`vite build`).
- **Build Guard Verification:** Running `VITE_DEMO_MODE=true npm run build` MUST exit non-zero and refuse to emit a production bundle.

## 2. GitHub Actions CI (`.github/workflows/ci.yml`)

- **Triggers:** Pushes and pull requests targeting `main`.
- **Job 1 (`verify-frontend`):** `ubuntu-latest`, Node.js `22` with npm cache -> `npm ci` -> `npm run lint` -> `npm test` -> `npm run build` -> verifies `VITE_DEMO_MODE=true npm run build` fails cleanly.
- **Job 2 (`verify-backend`):** `ubuntu-latest`, Python `3.12` + `postgres:16` service container (`norus_billwise_test` with `pg_isready` health check). Installs `backend/requirements.txt`, compiles backend Python modules + `deploy/integration`, verifies `NoDecode` import & `Settings`, runs `alembic upgrade head`, and runs `pytest -v -ra` with `NORUS_REQUIRE_POSTGRES_TESTS=1` and `NORUS_ALLOW_DESTRUCTIVE_MIGRATION_TEST=1`.

## 3. Backend Automated Tests & Destructive Migration Safety (`backend/tests/`)

Run offline unit, configuration, logging, schema, health/readiness, ORM metadata, cryptography/JWT security, and pre-connection migration safety tests without PostgreSQL (PostgreSQL integration & migration tests skip cleanly when `TEST_DATABASE_URL` is unset):

```bash
cd backend
pytest -v
```

Run the full suite including live PostgreSQL 16 migration checks and auth/pilot-invite/tenancy/RBAC API integration tests:

```bash
export TEST_DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5432/norus_billwise_test"
export NORUS_ALLOW_DESTRUCTIVE_MIGRATION_TEST=1
export NORUS_REQUIRE_POSTGRES_TESTS=1
pytest -v -ra
```

### Coverage Highlights (`backend/tests/`)
- `test_config.py`: `Settings` `NoDecode` CORS/proxies, secret guards (including hyphenated `-change-me`, `local-minio-*`, and `minioadmin` sample rejection), broad `TRUSTED_PROXIES` CIDR rejection in `staging`/`production`, production S3 SSE guard, ClamAV & S3 validation, `DB_POOL_*`, `DB_STATEMENT_TIMEOUT_MS`, `DB_SSL_MODE`, `effective_log_format`, and `effective_registration_mode`.
- `test_health_and_app.py`: `/api/v1/health`, `/api/v1/ready` (`200` when DB + ClamAV `zPING\0 -> PONG\0` + S3 `head_bucket` / local root are healthy; `503` redacted on unreachable DB, unreachable `clamd`, unreachable S3, or unwritable local storage without writing test objects or leaking buckets/paths/credentials), plus socket tests for `ClamAVDocumentScanner.ping()`.
- `test_logging.py`: Redaction of DB DSN credentials, `Bearer` tokens, auth/CSRF cookies, JWTs, `nbw_pilot_` tokens, and `storageKey`s; `RedactingContextFilter(suppress_exc_traceback=True)` + `JsonLogFormatter()` top-level `safe_extra` output and `ReadableTextFormatter` traceback suppression; `configure_logging` targeting `sys.stderr` with single `_norus_managed` handler deduplication; `stdout` JSON purity for storage/deletion CLI commands and child subprocess `stdout`/`stderr` separation; and `RequestIdMiddleware` inbound validation + `caplog` access-log `requestId`/`statusCode`/`durationMs` correlation.
- `test_pilot_registration.py` (PostgreSQL 16): Enforces `REGISTRATION_MODE=invite_only` (`403 PILOT_INVITE_REQUIRED` with zero DB side effects), email binding, strict `allowed_organization_name` enforcement (rejecting missing, blank, and mismatched organization names without consuming the token, while permitting normalized matches and unrestricted invites), atomic single-use token consumption, rejection of expired/revoked/reused tokens, `ThreadPoolExecutor` single-use race safety (`[201, 403]`), and `python -m app.maintenance create-pilot-invite` / `list-pilot-invites` / `revoke-pilot-invite` in-process and subprocess verification (pure JSON on `stdout`, redacted operational logs on `stderr`, and `get_settings.cache_clear()` isolation).
- `test_models.py` & `test_migrations.py`: 19-table parity (`pilot_invitations` included), `0001` -> `0005_pilot_invitations` linear chain, `op.f(...)` check-constraint parity, PostgreSQL constraint checks, `0003 -> 0002` data-compatible downgrade, and pre-connection destructive URL guards.
- `test_auth_and_tenancy.py`: Auth cookies, refresh rotation & family reuse detection, `POST /api/v1/auth/change-password` (Argon2id check, CSRF, cookie rotation, sibling session revocation, and `429` PostgreSQL per-IP/account rate limiting without cross-user lockout), RBAC workspace membership lifecycle, and multi-worker PostgreSQL rate limits.
- `test_security.py`, `test_suppliers.py`, `test_documents.py`, `test_storage_lifecycle.py`, `test_invoices.py`, `test_review.py`, `test_reports_and_audit.py`: Security, ClamAV scanning, S3/deletion outbox, reconciliation, human-review concurrency, and CSV export suites.

## 4. Live Staging / Local Docker Compose Integration Verification

Run on any Linux/macOS host with Docker + Docker Compose using synthetic test data only:

```bash
bash deploy/integration/run-compose-e2e.sh
```

This boots `postgres:16-alpine`, `clamav/clamav:stable`, `minio/minio` + `minio-init`, `migrate`, `backend`, `worker`, and `frontend` (Nginx `:8080`), fails fast with Compose diagnostic logs if `GET /api/v1/ready` (`200`) times out, and runs `deploy/integration/verify_stack.py` to verify:
1. SPA `/` security headers (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, CSP `frame-ancestors 'none'`).
2. Nginx `/api/v1/health` (`X-Request-ID` forwarding) and `/api/v1/ready` (`database=connected`, `scanner=connected`, `storage=accessible`).
3. Invite-only block (`403 PILOT_INVITE_REQUIRED`) -> CLI `create-pilot-invite` -> registration (`201`) -> replay rejection (`403`).
4. Disallowed upload magic-byte rejection (`415 UNSUPPORTED_MEDIA_TYPE`) -> multipart synthetic PDF upload -> live ClamAV `CLEAN` -> private MinIO S3 -> `/content` streaming through Nginx (`Content-Security-Policy: sandbox`, `X-Frame-Options: SAMEORIGIN`, exact PDF bytes).
5. Cross-workspace isolation (`404 WORKSPACE_NOT_FOUND` on foreign invoice & document content) and CSRF failure (`403 CSRF_TOKEN_INVALID` when `X-CSRF-Token` is omitted).
6. Invoice update -> human `/verify` (`confirmationNote`) -> verified invoice immutability lock (`409 VERIFIED_INVOICE_LOCKED`) -> CSV export (`export.csv`) with unauthenticated (`401`) and foreign-workspace (`404`) guards -> session `logout` invalidating subsequent `/auth/me` (`401`).
7. Direct live `clamd` `zINSTREAM` rejecting EICAR (`INFECTED`) and `python -m app.maintenance ops-health-summary` returning healthy status (`0`).

## 5. Sandbox Container Verification Boundary

Inside the Google AI Studio container:
- **Executed:** `npm ci`, `npm audit --omit=dev` (`0` vulnerabilities), `npm run lint`, `npm test`, `npm run build`, `VITE_DEMO_MODE=true npm run build` rejection check, `python3 -m compileall -q backend deploy/integration`, Python AST syntax validation across all `backend/` and `deploy/integration/` Python files, `python3 deploy/integration/verify_stack.py --help`, and `/usr/sbin/nginx -t` syntax validation against rendered `deploy/nginx/default.conf.template` profiles.
- **NOT RUN (Blocked by Container Runtime):** `pytest`, PostgreSQL 16 `alembic upgrade head`, and `docker compose` / live `clamd` / MinIO E2E execution (no third-party Python packages, `pytest`, PostgreSQL 16, ClamAV, or Docker daemon in sandbox). Synchronize changes to GitHub (`main`) and run GitHub Actions CI + `bash deploy/integration/run-compose-e2e.sh` on a Docker host to verify those live paths.
