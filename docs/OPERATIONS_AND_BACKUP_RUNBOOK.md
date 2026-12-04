# OPERATIONS, BACKUP & DISASTER RECOVERY RUNBOOK — NORUS BILLWISE

This runbook governs daily operations, database backups, object storage hygiene, malware incident response, and health monitoring for staging and production-candidate environments.

> **Safety Rule:** Every mutating maintenance CLI command defaults to read-only inspection (`dry_run`) unless an explicit cleanup/apply flag is provided. Always execute `dry_run` first and store output artifacts before applying destructive pruning.

---

## 1. Routine Operational CLI Commands (`python -m app.maintenance`)

All commands emit **pure sanitized JSON on `stdout`** and structured redacted logs on `stderr`:

```bash
cd backend

# 1. Instant dependency, storage, scanner, session, and outbox snapshot (exit 0 healthy, exit 2 degraded)
python -m app.maintenance ops-health-summary

# 2. Inspect pending / overdue / permanently failed storage deletion outbox jobs
python -m app.maintenance deletion-status --limit 50

# 3. Process queued deletion outbox jobs once (or run daemon worker with --interval-seconds 30)
python -m app.maintenance process-deletions --limit 50

# 4. Scan storage vs DB for orphaned blobs (dry-run default; never deletes unless --mode cleanup)
python -m app.maintenance reconcile-storage --mode dry-run

# 5. Inspect expired/revoked sessions & stale rate-limit buckets (>30 days old; dry-run default)
python -m app.maintenance prune-expired-auth-state --retention-days 30
# Only execute with --apply in scheduled maintenance windows:
python -m app.maintenance prune-expired-auth-state --retention-days 30 --apply

# 6. Controlled pilot onboarding invitation management
python -m app.maintenance create-pilot-invite --email partner@firm.in --organization-name "Firm LLP" --issued-by ops-admin
python -m app.maintenance list-pilot-invites
python -m app.maintenance revoke-pilot-invite --email partner@firm.in
```

---

## 2. Database Backup, Encryption & Restore Drill (PostgreSQL 16+)

**Note:** PostgreSQL backups and Point-in-Time Recovery (PITR) are managed at the infrastructure layer (not yet automated inside this repository) and **must be configured before external customer data is hosted**.

### Backup Policy Targets (Pilot Baseline)
- **RPO (Recovery Point Objective):** <= 15 minutes (continuous WAL archiving in managed PostgreSQL).
- **RTO (Recovery Time Objective):** <= 60 minutes to restore into an isolated replacement RDS / PostgreSQL 16 cluster.
- **Snapshots & Logical Exports:**
  - Automated daily physical snapshots retained >= 35 days, encrypted with KMS.
  - Pre-migration logical backup before every `alembic upgrade head`:
    ```bash
    pg_dump --format=custom --no-owner --no-privileges \
      --dbname="$DATABASE_URL" \
      --file="norus_billwise_pre_upgrade_$(date -u +%Y%m%dT%H%M%SZ).dump"
    ```
  - Encrypt `.dump` artifacts at rest (KMS / envelope encryption) in an access-restricted backup bucket.

### Quarterly Restore Drill SOP
1. Restore the latest encrypted snapshot or `.dump` into an isolated staging database (`norus_restore_drill`).
2. Run `alembic current` and verify revision matches target `head` (`0005_pilot_invitations`).
3. Verify row counts and integrity across `organizations`, `workspaces`, `documents`, `invoices`, `review_actions`, and `audit_events`.
4. Confirm document storage key existence against the restored `documents` table via `python -m app.maintenance reconcile-storage --mode dry-run` (checking `missingStorageObjectCount == 0`).
5. Record drill timestamp, RPO/RTO timings, and operator sign-off in internal compliance logs; drop temporary drill DB afterward.

---

## 3. Private Document Storage Lifecycle & Recovery (S3 / MinIO)

- **Bucket Hardening:**
  - Block ALL public ACLs and public bucket policies (`BlockPublicAcls`, `IgnorePublicAcls`, `BlockPublicPolicy`, `RestrictPublicBuckets`).
  - Enable **Bucket Versioning** so accidental deletions or corruption remain recoverable during retention windows.
  - Require default server-side encryption (`AES256` or `aws:kms`) and TLS-only bucket transport policy (`aws:SecureTransport == true`).
- **Deletion Outbox Failures:**
  - If `deletion-status` reports `failed > 0` or `overduePending > 0`, verify worker container health (`worker` service in Compose / ECS), inspect S3 IAM `s3:DeleteObject` permissions, and re-run `process-deletions` after fixing storage connectivity.

---

## 4. Malware Scanning (`clamd`) & Quarantine Incident Response

- Every document upload passes synchronously through `ClamAVDocumentScanner` (`zINSTREAM`) before receiving `CLEAN` status.
- If `clamd` detects `INFECTED`:
  1. The uploaded byte stream is immediately purged from temporary staging and never exposed via `/content`.
  2. The `documents` row records `scan_status='QUARANTINED'`, `scan_outcome_category='malware_detected'`, and `audit_events` emits a `document.scan_quarantined` warning record without leaking paths or internal scanner details.
  3. **Operator Response:** Review workspace audit events for repeat infected uploads, contact the workspace admin to verify endpoint compromise on the uploader's workstation, and never restore or manually open quarantined files.
- **Signature Freshness:** Monitor `freshclam` updates inside the ClamAV container/service; signatures older than 24 hours must trigger an operational warning.

---

## 5. Health Probes & Alerting Thresholds

| Signal | Probe / Command | Alert Threshold | Severity |
| :--- | :--- | :--- | :--- |
| API Liveness | `GET /api/v1/health` | Non-200 for 30s | Critical |
| Dependency Readiness | `GET /api/v1/ready` | `503` (`database`, `scanner`, or `storage` unreachable) for >= 2 consecutive checks | Critical |
| Deletion Outbox Backlog | `python -m app.maintenance deletion-status` | `overduePending > 0` or `failed > 0` | High |
| Orphaned Storage Blobs | `reconcile-storage --mode dry-run` | `missingStorageObjectCount > 0` | Critical |
| 5xx Error Spike | Nginx / `norus.access` stderr JSON logs | > 1% of `/api/v1/*` requests returning `500`/`503` over 5m | High |
| Auth Brute-Force Spike | `norus.access` `429 RATE_LIMITED` logs | Sustained spike on `/api/v1/auth/login` or `/change-password` | Medium |
