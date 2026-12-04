# RELEASE READINESS CHECKLIST — NORUS BILLWISE

> **Release Verdict Policy:** Do NOT authorize real-customer production traffic until Gates **A through G** are all marked `PASS` with executed evidence. Currently, **Gate A** is locally verified, **Gate B** passed on remote `main` `0b7d501214` (CI **#46**) pending synchronization of `deploy/.env.compose.example` + Task 008 doc updates, and **Gates C through G** remain open externally (`Staging Pilot: NOT READY`, `PRODUCTION DEPLOYMENT: NOT AUTHORIZED`).

---

## Gate A — Frontend Engineering & Build Hygiene
- [x] `npm run lint` (`tsc --noEmit` strict) exits `0`
- [x] `npm test` (`tests/*.test.ts`) passes 100% (auth cookies/CSRF, mappers, services, `demoMode` guard, `changePassword`/`logoutAll`/memberships)
- [x] `npm run build` succeeds cleanly with `VITE_DEMO_MODE=false`
- [x] `VITE_DEMO_MODE=true npm run build` aborts non-zero (hard production demo guard verified)
- [x] `npm audit --omit=dev` reports `0` runtime vulnerabilities
- [x] Zero `bun.lock` or unintended lockfiles tracked on `main` (`package-lock.json` preserved)

## Gate B — Backend Code, Database & CI (Run in GitHub Actions CI)
- [x] GitHub Actions CI **#46** (`0b7d5012148d44cf0819ba317de7806853d8dd89`) `verify-frontend` and `verify-backend` passed cleanly for Task 007 (`compileall`, `NoDecode` & `Settings`, `postgres:16` `alembic upgrade head`, `pytest -v -ra`)
- [ ] Publish remaining `deploy/.env.compose.example` + Task 008 documentation updates (`docs/STATUS.md`, `docs/NEXT_TASK.md`, `docs/RELEASE_CHECKLIST.md`) to GitHub `main`
- [ ] Confirm GitHub Actions CI passes on the updated commit containing `deploy/.env.compose.example`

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
- [x] Nginx config templates validated cleanly via `/usr/sbin/nginx -t` for both plain HTTP Compose and TLS HSTS profiles
- [ ] Live cloud staging provisioned with TLS 1.2+ edge termination, `APP_ENV=staging|production`, `COOKIE_SECURE=true`, HSTS, narrow `TRUSTED_PROXIES`, and managed secret injection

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
