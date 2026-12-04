# RELEASE READINESS CHECKLIST — NORUS BILLWISE

> **Release Verdict Policy:** Do NOT authorize real-customer production traffic until Gates **A through G** are all marked `PASS` with executed evidence. Local AI Studio sandbox verification leaves **Gate B** (GitHub CI PostgreSQL 16 + pytest) and **Gate C** (live Docker Compose E2E + cloud infra) pending external execution.

---

## Gate A — Frontend Engineering & Build Hygiene
- [x] `npm run lint` (`tsc --noEmit` strict) exits `0`
- [x] `npm test` (`tests/*.test.ts`) passes 100% (auth cookies/CSRF, mappers, services, `demoMode` guard, `changePassword`/`logoutAll`/memberships)
- [x] `npm run build` succeeds cleanly with `VITE_DEMO_MODE=false`
- [x] `VITE_DEMO_MODE=true npm run build` aborts non-zero (hard production demo guard verified)
- [x] `npm audit --omit=dev` reports `0` runtime vulnerabilities
- [x] Zero `bun.lock` or unintended lockfiles tracked

## Gate B — Backend Code, Database & CI (Run in GitHub Actions CI)
- [ ] Push updated workspace (including `deploy/.env.compose.example`, `deploy/env.*.example`) to GitHub `main`
- [ ] GitHub Actions `verify-frontend` job passes on latest commit
- [ ] GitHub Actions `verify-backend` job passes cleanly against `postgres:16`:
  - `python3 -m compileall backend deploy/integration`
  - `alembic upgrade head` (`0001` -> `0005_pilot_invitations`)
  - `pytest -v -ra` (all existing 180+ tests + new `test_config.py` & `test_auth_and_tenancy.py` `change-password` tests green)

## Gate C — Live Container Stack E2E (Run on Docker Host)
- [ ] `bash deploy/integration/run-compose-e2e.sh` passes end-to-end against live `postgres:16`, `clamd`, `minio`, `migrate`, `backend`, `worker`, and `frontend` Nginx proxy using synthetic data only
- [ ] Confirm `GET /api/v1/ready` returns `200` (`database=connected`, `scanner=connected`, `storage=accessible`)
- [ ] Confirm `python -m app.maintenance ops-health-summary` returns exit `0` (`healthy: true`)

## Gate D — Security Hardening & Configuration Controls
- [x] `Settings` rejects hyphenated/sample placeholder secrets (`-change-me`, `local-minio-*`, `minioadmin`, etc.) in `staging`/`production`
- [x] `Settings` rejects broad `TRUSTED_PROXIES` CIDRs in `staging`/`production`
- [x] `Settings` rejects `S3_SERVER_SIDE_ENCRYPTION=none` in `production`
- [x] Authenticated `POST /api/v1/auth/change-password` enforces Argon2id verification, CSRF, rate-limit, current cookie rotation, and sibling session revocation
- [x] `SettingsPage` rounding tolerance matches DB constraint (`0.00..10.00`), exposes password rotation, `Sign Out All`, and RBAC Workspace Team management
- [ ] Live cloud staging provisioned with TLS 1.2+ edge termination, `APP_ENV=staging|production`, `COOKIE_SECURE=true`, HSTS, and managed secret injection

## Gate E — Backup, PITR & Operations Readiness
- [x] Operational runbook documented (`docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`)
- [x] CLI tools ready: `ops-health-summary`, `deletion-status`, `process-deletions`, `reconcile-storage`, `prune-expired-auth-state`, `*-pilot-invite`
- [ ] Managed PostgreSQL daily snapshots + continuous WAL archiving enabled
- [ ] At least one PostgreSQL backup restore + `reconcile-storage --mode dry-run` drill executed and signed off
- [ ] External alerts configured for `/api/v1/ready`, `5xx` spikes, `deletion-status` backlog, and `freshclam` staleness

## Gate F — Auth Recovery & Product Scope Completeness
- [ ] Transactional email verification (`users.email_verified_at`) & forgot-password recovery implemented (deferred to Track 005)
- [ ] Workspace storage quota limits & DBA append-only role grants on `review_actions`/`audit_events` applied

## Gate G — Commercial & Legal Go-Live Sign-Off
- [x] Draft positioning, Terms/Privacy/DPA baselines prepared (`docs/COMMERCIAL_READINESS.md`)
- [ ] Qualified legal counsel reviews and approves Terms of Service, Privacy Policy, and DPA
- [ ] Named pilot operator & security approver sign off before inviting first external pilot organization
