# USER & WORKSPACE ADMIN GUIDE — NORUS BILLWISE

NORUS BILLWISE is a workspace for Chartered Accountants, bookkeeping practices, and finance teams to stage supplier invoice documents, reconcile Indian GST arithmetic (`CGST`, `SGST`, `IGST`, `Cess`), and complete mandatory human review before export.

> **Important Scope Notice:** Current releases perform **manual structured entry and arithmetic reconciliation alongside uploaded source documents**. Automated OCR/AI field extraction is planned for a future release and is not enabled yet.

---

## 1. Onboarding & Account Access

1. **Staging / Pilot Sign-Up (`invite_only` mode):**
   - Switch to **Register** on the sign-in screen.
   - Enter your **Full Name**, **Work Email**, **Firm / Practice Name**, **Password** (minimum **12** non-whitespace characters), and the single-use **Pilot Invitation Token** (`nbw_pilot_...`) issued by your NORUS administrator.
   - Note: Pilot tokens are bound to your exact email address (and firm name if restricted) and expire after 72 hours.
2. **Existing Users:** Sign in with your email and password. Sessions use secure `HttpOnly` cookies with automatic short-lived refresh rotation.
3. **Changing Password & Managing Sessions:**
   - Open **Settings -> Account Security & Sessions**.
   - Enter your current password and new 12+ character password to update credentials; all other active browser/device sessions are immediately signed out.
   - Use **Sign Out All Devices** (with inline confirmation) if a laptop/device is lost or shared.

---

## 2. Workspace Roles & Permissions Matrix

| Capability | `WORKSPACE_ADMIN` | `REVIEWER` | `UPLOADER` | `VIEWER` |
| :--- | :---: | :---: | :---: | :---: |
| View Dashboard, Invoices, Suppliers, Reports | Yes | Yes | Yes | Yes |
| Upload PDF/PNG/JPEG/WEBP Invoices & Stage Drafts | Yes | Yes | Yes | No |
| Edit Invoice Metadata, Tax Split & Field Notes | Yes | Yes | Drafts only | No |
| Verify, Flag, Resolve Flags, or Reopen Invoices | Yes | Yes | No | No |
| Delete Non-Verified Invoices (`document_deletion_outbox`) | Yes | Yes | No | No |
| Export Formula-Safe Accounting CSV | Yes | Yes | No | Yes |
| Edit Workspace GST Settings & Rounding Tolerance | Yes | No | No | No |
| Add / Suspend / Change Role / Remove Workspace Members | Yes | No | No | No |

*Workspace Admins can manage team access directly in **Settings -> Workspace Team & Roles** (target users must belong to the same organization; removing or suspending the sole active `WORKSPACE_ADMIN` is blocked to prevent tenant lockout).*

---

## 3. Invoice Staging, Scanning & GST Review Workflow

1. **Upload Document (`Upload Invoice` button):**
   - Accepted formats: PDF, PNG, JPEG, WEBP (up to `15 MB` file size / `16 MiB` request cap).
   - Files are validated by MIME + magic bytes and scanned synchronously via ClamAV:
     - `CLEAN`: Document renders in the split-screen Review Centre (`Content-Security-Policy: sandbox` for PDFs).
     - `QUARANTINED`: Malware detected; file is purged and blocked from viewing.
     - `SCAN_FAILED`: Scanner unreachable; fail-closed block (`422` / `503`), retry once service recovers.
2. **Review Centre & GST Reconciliation (`Review Centre` tab):**
   - Compare invoice document on the left pane with structured GST breakdown on the right pane (`Taxable`, `Discount`, `CGST`, `SGST`, `IGST`, `Cess`, `Freight`, `Other Charges`, `Round-Off`, `Total`).
   - Fixed-point `Decimal` math flags `VARIANCE_DETECTED` whenever `Declared Total` diverges from `Computed Expected Total` by more than workspace `roundingTolerance` (`0.00–10.00 INR`), or when line-item sums disagree with header `taxableAmount`.
   - **Advisory Duplicate Warnings:** Matching supplier GSTIN/normalized invoice number/date surfaces a warning banner for human verification (never auto-rejected).
3. **Human Sign-Off (`Verify Invoice` vs `Flag Issue`):**
   - Invoices remain `PENDING_REVIEW` until a `REVIEWER` or `WORKSPACE_ADMIN` explicitly clicks **Verify Invoice**.
   - If a variance exists, the reviewer must check **Acknowledge Reconciliation Variance** and record an audit note before verification succeeds.
   - Verified invoices can be audited chronologically under **Review History** and reopened cleanly via **Reopen to Pending** if corrections are required.
4. **GST Export (`Reports` tab -> `Export Accounting CSV`):**
   - Exports workspace-scoped invoices with formula-injection neutralization and `Cache-Control: private, no-store` headers.
