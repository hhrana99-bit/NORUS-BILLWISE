# CONFIGURATION — Environment Variables & Hardening Matrix

All backend runtime configuration is validated fail-closed on startup by `Settings` in `backend/app/core/config.py`. Invalid settings refuse process startup rather than silently falling back to insecure defaults.

---

## 1. Environment Templates

| Template File | Intended Usage | Secret Policy |
| :--- | :--- | :--- |
| `.env.example` | Frontend Vite dev server (`npm run dev`) | Contains `VITE_API_BASE_URL` and `VITE_DEMO_MODE=false` (no secrets). |
| `backend/.env.example` | Local native backend (`uvicorn app.main:app`) | Local Postgres + `dev_stub_clean` placeholder; never deploy directly. |
| `deploy/.env.compose.example` | Local Docker Compose integration (`docker-compose.yml`) | Uses HTTP on `127.0.0.1:8080`, local MinIO, and sample `*-change-me` credentials. **Never use for shared staging or production.** |
| `deploy/env.staging.example` | Shared HTTPS staging topology | Safe `REPLACE_WITH_...` templates, `COOKIE_SECURE=true`, `DB_SSL_MODE=require`, S3 `AES256`, narrow `TRUSTED_PROXIES`. |
| `deploy/env.production.example` | Cloud production topology | `APP_ENV=production`, `COOKIE_SECURE=true`, `DB_SSL_MODE=verify-full`, `S3_SERVER_SIDE_ENCRYPTION=aws:kms`, HSTS enabled. |

---

## 2. Backend Environment Variable Inventory

### Application, Pilot Access & Logging
- `APP_NAME` (`NORUS BILLWISE API`): API title metadata.
- `APP_ENV` (`development` | `test` | `staging` | `production`): Controls strict security enforcement.
- `REGISTRATION_MODE` (`auto` | `open` | `invite_only`): `auto` resolves to `invite_only` in `staging`/`production` and `open` in `development`/`test`.
- `PILOT_INVITATION_EXPIRE_HOURS` (`72`, bounds `1..720`): Default TTL for `create-pilot-invite`.
- `LOG_LEVEL` (`INFO`): Root logging threshold (`DEBUG`, `INFO`, `WARNING`, `ERROR`).
- `LOG_FORMAT` (`auto` | `json` | `text`): `auto` selects `json` in `staging`/`production`. All operational/HTTP access logs write strictly to `stderr`; CLI JSON reports write strictly to `stdout`.

### Database & Connection Pooling
- `DATABASE_URL` (required): PostgreSQL DSN (`postgresql+psycopg://...` or `postgresql://...`). Rejects SQLite/MySQL/non-Postgres URLs.
- `DB_POOL_SIZE` (`10`, `1..100`), `DB_MAX_OVERFLOW` (`20`, `0..100`), `DB_POOL_TIMEOUT_SECONDS` (`30`, `1..120`), `DB_POOL_RECYCLE_SECONDS` (`1800`, `60..86400`).
- `DB_STATEMENT_TIMEOUT_MS` (`30000`): Server-enforced statement timeout (`1000..600000`, or `0` only in dev/test; **`0` is rejected in `staging`/`production`**).
- `DB_SSL_MODE` (`auto` | `disable` | `allow` | `prefer` | `require` | `verify-ca` | `verify-full`): Conflicts with `DATABASE_URL` `?sslmode=...` are rejected. In `production`, `disable`/`allow` are always rejected, and non-loopback hosts default `auto -> require` and reject `prefer`.

### Cookies, CORS, JWT & Proxy Trust
- `JWT_SECRET_KEY` (required, min `32` chars): Signing secret for `15`-minute `HttpOnly` access tokens.
- `ACCESS_TOKEN_EXPIRE_MINUTES` (`15`), `REFRESH_TOKEN_EXPIRE_DAYS` (`14`), `INVITATION_EXPIRE_HOURS` (`72`).
- `COOKIE_SECURE` (`true`): Must be `true` in `staging`/`production`.
- `CORS_ORIGINS` (`["http://localhost:3000"]`): Explicit origin list; wildcard `*` is rejected.
- `TRUSTED_PROXIES` (`[]`): Reverse-proxy IPs/CIDRs permitted to supply `X-Forwarded-For`. Empty list disables forwarded-header trust. Wildcards (`*`) and default routes (`0.0.0.0/0`, `::/0`) are always rejected. **In `staging`/`production`, broad RFC1918/ULA CIDRs (`prefixlen < 16`, `192.168.0.0/16`, IPv6 `prefixlen < 32`) are rejected** — specify narrow proxy subnets such as `/24`–`/32`.

### Private Document Storage & Lifecycle
- `DOCUMENT_STORAGE_BACKEND` (`local` | `s3`): Object storage adapter.
- `DOCUMENT_STORAGE_ROOT` (`./var/documents`): Filesystem root for `local` backend.
- `S3_BUCKET`, `S3_REGION` (`ap-south-1`), `S3_ENDPOINT_URL`, `S3_KEY_PREFIX`, `S3_USE_PATH_STYLE` (`false`).
- `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY`: Must be both supplied or both omitted (IAM role auth).
- `S3_SERVER_SIDE_ENCRYPTION` (`AES256` | `aws:kms` | `none`): `aws:kms` requires `S3_KMS_KEY_ID`. **`none` is rejected in `production` when `DOCUMENT_STORAGE_BACKEND=s3`.**
- `DOCUMENT_DELETION_MAX_ATTEMPTS` (`5`), `DOCUMENT_DELETION_BASE_BACKOFF_SECONDS` (`30`), `DOCUMENT_DELETION_MAX_BACKOFF_SECONDS` (`3600`), `DOCUMENT_DELETION_LEASE_SECONDS` (`300`), `DOCUMENT_DELETION_BATCH_SIZE` (`50`).
- `ORPHAN_RECONCILIATION_MODE` (`dry_run` | `cleanup`), `ORPHAN_RECONCILIATION_MIN_AGE_SECONDS` (`3600`, min `60` in `staging`/`production`), `ORPHAN_RECONCILIATION_BATCH_SIZE` (`500`).

### Malware Scanning
- `DOCUMENT_SCANNER_MODE` (`clamav` | `dev_stub_clean` | `disabled`): **Must be `clamav` in `staging`/`production`.**
- `CLAMAV_HOST` (`127.0.0.1`), `CLAMAV_PORT` (`3310`), `CLAMAV_SOCKET_PATH`, `CLAMAV_TIMEOUT_SECONDS` (`10.0`, `<= 120`).

### Auth & Document Rate Limits
- `RATE_LIMIT_ENABLED` (`true`), `RATE_LIMIT_WINDOW_SECONDS` (`60`)
- `LOGIN_RATE_LIMIT_MAX_ATTEMPTS` (`10`), `REGISTER_RATE_LIMIT_MAX_ATTEMPTS` (`10`), `REFRESH_RATE_LIMIT_MAX_ATTEMPTS` (`30`)
- `DOCUMENT_RATE_LIMIT_WINDOW_SECONDS` (`60`)
- `DOCUMENT_UPLOAD_RATE_LIMIT_MAX_REQUESTS` (`30`), `DOCUMENT_UPLOAD_WORKSPACE_RATE_LIMIT_MAX_REQUESTS` (`20`)
- `DOCUMENT_STREAM_RATE_LIMIT_MAX_REQUESTS` (`120`), `DOCUMENT_STREAM_WORKSPACE_RATE_LIMIT_MAX_REQUESTS` (`60`)

---

## 3. Staging & Production Secret Rejection Rules

When `APP_ENV` is `staging` or `production`, `Settings` normalizes `JWT_SECRET_KEY`, `DATABASE_URL` password, and `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` (stripping whitespace, hyphens, and underscores) and rejects any value matching sample or placeholder markers (`CHANGE_ME`, `change-me`, `REPLACE_WITH`, `LOCAL_COMPOSE`, `LOCAL_MINIO`, `minioadmin`, `postgres`, `password`, `secret`).
