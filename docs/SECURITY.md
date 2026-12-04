# SECURITY ARCHITECTURE & THREAT MODEL — NORUS BILLWISE

## 1. Security Design Principles

1. **Fail-Closed Defaults:** Configuration validation (`backend/app/core/config.py`), malware scanning (`SCAN_FAILED` / `QUARANTINED` blocks download), proxy IP parsing (`TRUSTED_PROXIES=[]` ignores `X-Forwarded-For`), and pilot gating (`REGISTRATION_MODE=auto` -> `invite_only` in `staging`/`production`) all fail closed.
2. **Mandatory Human Sign-Off:** Invoices cannot be verified automatically; variance above `roundingTolerance` requires explicit `confirmVarianceAcknowledgment`, open flags require resolution, and `requireHumanReview` cannot be disabled via API or DB (`CHECK` constraint).
3. **Tenant Isolation & Anti-Enumeration:** Every tenant query scopes strictly by `(organization_id, workspace_id)` and returns `404` on foreign workspace/resource IDs. Organization invitations and pilot invites hash raw tokens with SHA-256 at rest and display tokens once at issuance.
4. **No Client Secret Storage:** Authentication tokens live in `HttpOnly`, `SameSite=Lax` (`Secure=true` in protected envs) cookies, never in `localStorage`/`sessionStorage` or JSON payloads.

---

## 2. Implemented Controls Matrix

| Domain | Control Implementation | Verification File(s) |
| :--- | :--- | :--- |
| Password Storage | Argon2id (`argon2-cffi`) with transparent rehash-on-login, dummy hash verify on unknown emails (timing defense), min 12 non-whitespace chars | `backend/app/core/security.py`, `backend/app/schemas/auth.py` |
| Session & Rotation | `HS256` 15-min JWTs bound to DB `user_sessions.id`; 14-day refresh rotation with token-family reuse detection; `POST /auth/change-password` rotates active cookies and revokes all sibling sessions (`PASSWORD_CHANGED`); `POST /auth/logout-all` revokes all active sessions | `backend/app/services/auth_service.py`, `backend/app/api/v1/auth.py` |
| CSRF & Origin Checks | `Origin`/`Referer` allowlist against explicit `CORS_ORIGINS` + double-submit `norus_csrf_token` cookie paired with `X-CSRF-Token` header on all mutations (including `/auth/refresh`, `/auth/logout`, `/auth/logout-all`, `/auth/change-password`) | `backend/app/core/deps.py`, `src/services/apiClient.ts` |
| Multi-Worker Rate Limiting | Atomic PostgreSQL `INSERT ... ON CONFLICT DO UPDATE` buckets covering `login` (dual `ip` and `ip+acct` keys to prevent cross-IP lockout DoS), `register`, `refresh`, `change_password`, document `upload`, and document `stream` | `backend/app/services/rate_limit_service.py` |
| Pilot Access Control | Single-use SHA-256 hashed, email-bound, optional-org-bound `pilot_invitations` consumed inside `SELECT ... FOR UPDATE` transactions | `backend/app/services/pilot_invite_service.py`, `0005_pilot_invitations` |
| Document Security | Magic-byte header verification, bounded `16 MiB` request body middleware, synchronous ClamAV `zINSTREAM`, `CLEAN`-only streaming, `Content-Security-Policy: sandbox` on inline PDFs, `X-Content-Type-Options: nosniff`, attachment download for images | `backend/app/services/storage_service.py`, `backend/app/services/scanner_service.py` |
| CSV Formula Neutralization | Escapes leading `=`, `+`, `-`, `@`, `\t`, `\r` (even after leading whitespace) and strips NUL bytes on CSV export & client helpers | `backend/app/services/report_service.py`, `src/services/reportService.ts` |
| Logging & Error Redaction | Recursive & regex redaction of DSN credentials, `Bearer` headers, cookies, JWTs, `nbw_pilot_` tokens, and `storageKey`s; tracebacks suppressed in `staging`/`production`; sanitized `500 INTERNAL_ERROR` responses with `requestId` | `backend/app/core/logging.py`, `backend/app/core/errors.py` |
| Production Build Guard | `vite.config.ts` aborts production bundle if `VITE_DEMO_MODE="true"` | `vite.config.ts`, `tests/demoMode.test.ts` |

---

## 3. Known Deferred Security & Infrastructure Gaps (Blocking Live Customer Production)

The following items are external infrastructure or planned Track 005 items and **must be completed before onboarding real customer PII/financial invoices**:
1. **TLS 1.2+ Edge Termination & Managed Secrets:** Deploy behind managed HTTPS load balancer/ingress with ACM/LetsEncrypt certificates and cloud secret injection (no plain `.env` files on host disks).
2. **Managed PostgreSQL WAL PITR & Backup Drills:** Provision automated encrypted backups and run the quarterly restore verification drill (`docs/OPERATIONS_AND_BACKUP_RUNBOOK.md`).
3. **Email Verification & Self-Service Password Recovery:** Authenticated in-session `POST /auth/change-password` and `POST /auth/logout-all` are implemented; out-of-band transactional email verification (`users.email_verified_at`) and forgot-password token flows await transactional email provider integration.
4. **DBA Append-Only Privileges:** Configure PostgreSQL application role grants to allow `SELECT, INSERT` (no `UPDATE`/`DELETE`) on `review_actions` and `audit_events`.
5. **Live Verification Pending Environment Execution:** `pytest` (PostgreSQL 16) and live Docker Compose integration tests (`deploy/integration/run-compose-e2e.sh`) cannot run inside the AI Studio sandbox and must pass cleanly in GitHub Actions CI + Docker host verification after push.
