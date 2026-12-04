# COMMERCIAL READINESS & LEGAL DRAFT BOUNDARIES — NORUS BILLWISE

> **Status:** Release Candidate Commercial & Legal Reference. Draft legal notices below are structured product baselines prepared for pilot readiness and **must be reviewed and approved by qualified legal counsel before public commercial launch or real customer onboarding**.

---

## 1. Ideal Customer Profile (ICP) & Positioning

- **Company / Product:** NORUS AI — **NORUS BILLWISE** (*Beyond the World.*)
- **Primary Target Market (Phase 1):**
  1. Chartered Accountancy (CA) & tax advisory practices in India managing recurring monthly AP/GST invoice verification across multiple client workspaces.
  2. SME finance & bookkeeping teams (10–250 employees) preparing purchase registers, CGST/SGST/IGST splits, and audit trails ahead of GSTR-2B reconciliation.
- **Core Value Proposition:**
  - Multi-tenant firm/client workspace isolation (`Organization` -> `Workspace`).
  - Malware-scanned private document staging paired side-by-side with exact `Decimal` GST arithmetic checks and advisory duplicate detection.
  - Mandatory human verification gate + immutable compliance audit log (`review_actions`, `audit_events`) so accounting sign-off remains defensible.

---

## 2. Proposed Packaging & Implementation Boundary

*Note: Billing, subscription metering, and payment gateway integrations (Razorpay/Stripe) are **NOT** implemented in the codebase yet. Controlled pilot onboarding currently uses `pilot_invitations` and organization provisioning via CLI.*

| Indicative Pilot Tier | Intended Fit | Included Capabilities (Currently Built) | Planned Entitlements (Track 005+) |
| :--- | :--- | :--- | :--- |
| **Controlled Pilot** | Design-partner CA firms (1–5 workspaces) | Invite-only provisioning, multi-workspace RBAC, private S3/ClamAV document staging, manual GST reconciliation, CSV export | Automated backups/PITR, custom SLA alerting, quota enforcement |
| **Practice Pro** | Growing CA & bookkeeping firms | Multiple client workspaces, unlimited reviewer seats (within org quota), full audit history export | Email verification/reset, Zoho/Tally export adapters, OCR candidate assist |

---

## 3. Draft Legal & Compliance Baselines (Requires Counsel Sign-Off)

### A. Terms of Service Summary (Draft Key Clauses for Pilot Agreements)
- **Human Verification Responsibility:** Customer acknowledges NORUS BILLWISE provides structured document staging, arithmetic reconciliation helpers, and advisory duplicate warnings; all tax filings, GST credit claims, and accounting entries remain solely under the professional review and sign-off of Customer's authorized personnel.
- **Pilot / Staging Prohibition:** Customers must not upload confidential production data into non-TLS or local integration environments; live data is permitted only after formal production security sign-off.
- **Acceptable Use & Malware:** Uploading malicious executables or intentionally probing cross-tenant endpoints is grounds for immediate account/session suspension.

### B. Privacy Policy & Data Handling Disclosures (Draft Key Disclosures)
- **Data Collected:** Account identity (`fullName`, `email`, Argon2id password hash), organization/workspace entity tax identifiers (`GSTIN`, `PAN`, registered address), uploaded invoice files, structured invoice metadata, and IP/User-Agent security audit logs (`user_sessions`, `audit_events`).
- **Strictly Necessary Security Cookies:** Application sets `norus_access_token` (`HttpOnly`), `norus_refresh_token` (`HttpOnly`), and `norus_csrf_token` solely for authentication and CSRF protection (no third-party advertising cookies).
- **Retention & Deletion:** Deleting non-verified invoices enqueues durable object erasure via `document_deletion_outbox`; expired sessions and rate-limit buckets are pruned via `prune-expired-auth-state`.

### C. Data Processing Addendum (DPA) & India Regulatory Alignment (Draft — Counsel Review Pending)
- **India DPDP Act, 2023 & GDPR Principles:** Customer (CA firm or business) acts as Data Fiduciary / Controller; NORUS acts as Data Processor hosting tenant-isolated PostgreSQL rows and private encrypted S3 document objects (`ap-south-1` default). Personal data processing is limited to identity, access control, and statutory/audit logging, with deletion hooks via `document_deletion_outbox` and `prune-expired-auth-state`.
- **Statutory Tax Record Retention (CGST Act Section 36 / Income Tax Act):** Under Indian GST and Income Tax rules, taxpayers and CA practices typically must retain purchase invoices and tax reconciliation records for up to 8 years (72 months from annual return due date / assessment windows). Customers must maintain external statutory archival/exports before executing soft-deletions or purge schedules, as `document_deletion_outbox` permanently erases source objects for soft-deleted non-verified records.
- **ICAI & Professional Accounting Accountability:** NORUS BILLWISE enforces `requireHumanReview=true` and append-only `review_actions` logs (`actorUserId`, `varianceAcknowledged`, timestamps); it is an operational workbench and not an automated statutory return filing engine or GSTR-2B API client.
- **Technical Safeguards:** TLS in transit (`DB_SSL_MODE=require|verify-full`, HTTPS edge termination), AES-256/KMS encryption at rest, Argon2id hashing, synchronous ClamAV malware scanning, strict multi-tenant workspace scoping, and append-only audit trails.
- **Breach Notification & Sub-Processors:** Cloud infrastructure (PostgreSQL host, S3-compatible object storage, container runtime) must be disclosed to pilot customers prior to production activation, with counsel-approved DPDP/incident escalation clauses.

---

## 4. Target Pilot Support & Uptime SLA Framework (Target Design Only — Not Active)

> **Important:** No live uptime SLA guarantee or 24x7 support obligation is active until cloud hosting, external readiness probing, alerting, and backup PITR are provisioned and signed off (`docs/RELEASE_CHECKLIST.md`).

| Environment / Phase | Target Monthly Availability | Target Recovery Objectives (Requires Managed PITR) | Incident Response Target (Pilot Hours) |
| :--- | :---: | :---: | :--- |
| **Controlled Pilot (Phase 1)** | Best-effort / 99.5% target | RPO ≤ 15 min · RTO ≤ 2 hours (once WAL PITR enabled) | Sev-1 Outage: ≤ 2 hours · Sev-2 Defect: ≤ 1 business day (IST) |
| **Production Practice Pro (Planned)** | 99.9% target | RPO ≤ 5 min · RTO ≤ 1 hour | 24x7 automated `/api/v1/ready` + DB/ClamAV/S3 paging |

