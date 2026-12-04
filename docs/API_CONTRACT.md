# API CONTRACT — NORUS BILLWISE

**API Prefix:** `/api/v1`  
**Framework:** FastAPI + Pydantic v2  
**Milestone:** Release Candidate Hardening (Auth, Organizations/Workspaces/RBAC, Pilot Invites, Password Rotation, Suppliers, Documents/ClamAV/S3, Invoices/GST Reconciliation, Human Review, Reports/CSV Export, Operations Readiness)

---

## 1. Global API Conventions

- **Content Type:** `application/json` (except document uploads via `multipart/form-data`, file downloads via binary stream, and CSV export via `text/csv; charset=utf-8`).
- **Field Naming (`camelCase` Wire Format):** All JSON request payloads, JSON response payloads, query parameters, and multipart form fields use **`camelCase`** to match the React TypeScript frontend (`src/types/domain.ts`). Python internal variables, SQLAlchemy ORM fields, and PostgreSQL database columns remain `snake_case` via a shared Pydantic `ApiModel` base (`alias_generator=to_camel`, `populate_by_name=True`, `extra="forbid"`).
- **Monetary Values:** Serialized as fixed 2-decimal strings (e.g., `"147500.00"`) or exact decimal strings to prevent JavaScript IEEE-754 floating-point drift.
- **Browser Cookie Authentication & CSRF Protection:**
  - Authentication relies strictly on secure cookies (`norus_access_token` with `HttpOnly; Secure; SameSite=Lax; Path=/api/v1`, and `norus_refresh_token` with `HttpOnly; Secure; SameSite=Lax; Path=/api/v1/auth`).
  - **Tokens are never returned in JSON response bodies and must never be stored in `localStorage` or `sessionStorage`.** Frontend requests pass `credentials: 'include'`.
  - Every state-changing request (`POST`, `PATCH`, `PUT`, `DELETE`) other than `/auth/login` and `/auth/register` requires a matching `X-CSRF-Token` header paired with the `norus_csrf_token` cookie plus strict `Origin` / `Referer` validation against configured `CORS_ORIGINS`.
  - `POST /auth/register` and `POST /auth/login` enforce `Origin` / `Referer` allowlist validation (rejecting mismatched origins globally and missing `Origin`/`Referer` in `staging`/`production` with `403 CSRF_TOKEN_INVALID`) without requiring a pre-existing CSRF cookie.
- **Tenant Isolation Rule:** Every workspace endpoint carries `{workspaceId}` in the path. Requests for a `workspaceId` or child resource outside the authenticated user's active organization and workspace memberships return `404 Not Found` (preventing cross-tenant UUID enumeration).
- **Standard Error Envelope:**

```json
{
  "error": {
    "code": "VARIANCE_ACKNOWLEDGMENT_REQUIRED",
    "message": "Invoice or line-item reconciliation variance requires explicit human confirmation before verification.",
    "details": {
      "varianceAmount": "1000.00",
      "computedExpectedTotal": "54870.00",
      "declaredTotal": "55870.00",
      "lineItemVarianceAmount": "0.00"
    },
    "requestId": "req_01J9X7K2..."
  }
}
```

---

## 2. Authentication Endpoints

### `POST /api/v1/auth/register`
- **Purpose:** Register a new user account and optionally bootstrap an initial Organization + Workspace, setting authentication and CSRF cookies. Password must contain at least 12 non-whitespace characters.
- **Auth:** Public (`Origin`/`Referer`-validated, PostgreSQL multi-worker rate-limited by client IP).
- **Request Body:**
  ```json
  {
    "email": "ananya@deshmukhca.example",
    "password": "StrongPassword!123",
    "fullName": "CA Ananya Deshmukh",
    "organizationName": "Deshmukh & Associates CA",
    "firmType": "Chartered Accountancy Practice"
  }
  ```
- **Response (`201 Created`):**
  ```json
  {
    "user": { "id": "uuid", "email": "ananya@deshmukhca.example", "fullName": "CA Ananya Deshmukh", "isActive": true },
    "organization": { "id": "uuid", "name": "Deshmukh & Associates CA", "slug": "deshmukh-associates-ca", "firmType": "Chartered Accountancy Practice", "role": "ORG_OWNER" },
    "workspace": { "workspaceId": "uuid", "organizationId": "uuid", "name": "Deshmukh & Associates CA", "workspaceCode": "WS-DEFAULT-001", "role": "WORKSPACE_ADMIN" },
    "sessionExpiresAt": "2026-11-30T10:30:00Z"
  }
  ```
  *(Note: `organization` and `workspace` are `null` when `organizationName` is omitted; tokens are set strictly via `HttpOnly` cookies and omitted from the body.)*
- **Errors:** `403 CSRF_TOKEN_INVALID`, `409 EMAIL_ALREADY_EXISTS`, `409 ORGANIZATION_SLUG_CONFLICT`, `422 VALIDATION_ERROR`, `429 RATE_LIMITED` (`Retry-After` header).

### `POST /api/v1/auth/login`
- **Purpose:** Authenticate user via Argon2id password check, create a `user_sessions` record, emit organization-scoped `auth.login` audit event (`workspace_id = null`), and issue `HttpOnly` access/refresh cookies plus `norus_csrf_token`.
- **Auth:** Public (`Origin`/`Referer`-validated, PostgreSQL multi-worker rate-limited by client IP and `(client_ip, normalized_account)` bucket to avoid cross-IP account lockout DoS).
- **Request Body:** `{ "email": "...", "password": "..." }`
- **Response (`200 OK`):**
  ```json
  {
    "user": { "id": "uuid", "email": "ananya@deshmukhca.example", "fullName": "CA Ananya Deshmukh", "isActive": true },
    "workspaces": [
      { "workspaceId": "uuid", "organizationId": "uuid", "name": "Deshmukh & Associates CA", "workspaceCode": "WS-DEFAULT-001", "role": "WORKSPACE_ADMIN" }
    ],
    "sessionExpiresAt": "2026-11-30T10:30:00Z"
  }
  ```
  Sets `Set-Cookie` headers (`norus_access_token`, `norus_refresh_token`, `norus_csrf_token`).
- **Errors:** `401 INVALID_CREDENTIALS`, `403 ACCOUNT_DISABLED`, `403 CSRF_TOKEN_INVALID`, `429 RATE_LIMITED` (`Retry-After` header).

### `POST /api/v1/auth/refresh`
- **Purpose:** Validate and rotate the `norus_refresh_token` cookie, create a linked replacement `user_sessions` row, revoke the previous refresh row (`rotated_at`), and issue fresh access, refresh, and CSRF cookies.
- **Auth:** Refresh cookie (`norus_refresh_token`) + `X-CSRF-Token` header (`Origin`/`Referer`-validated, PostgreSQL rate-limited).
- **Response (`200 OK`):** `{ "refreshed": true, "sessionExpiresAt": "2026-11-30T10:45:00Z" }` + rotated `Set-Cookie` headers.
- **Errors:** `401 SESSION_EXPIRED_OR_REVOKED` (triggers full token-family revocation if replay of a rotated token is detected), `403 CSRF_TOKEN_INVALID`, `429 RATE_LIMITED` (`Retry-After` header).

### `POST /api/v1/auth/logout`
- **Purpose:** Revoke current `user_sessions` row (`USER_LOGOUT`), immediately invalidate the `sid`-linked access cookie, and expire all three cookies (`Max-Age=0`).
- **Auth:** Access cookie (`norus_access_token`) and/or refresh cookie + `X-CSRF-Token` header.
- **Response (`204 No Content`)**

### `POST /api/v1/auth/logout-all`
- **Purpose:** Revoke all active `user_sessions` rows for the authenticated user (`LOGOUT_ALL`), terminating sessions across all devices and clearing local cookies.
- **Auth:** Access cookie + `X-CSRF-Token` header.
- **Response (`204 No Content`)**

### `POST /api/v1/auth/change-password`
- **Purpose:** Verify the user's current password via Argon2id, update the password hash (requiring 12+ non-whitespace characters different from `currentPassword`), revoke all other active `user_sessions` rows (`PASSWORD_CHANGED`), issue fresh rotated `HttpOnly` access/refresh/CSRF cookies for the current caller, and emit an organization-scoped `auth.password_changed` audit event.
- **Auth:** Valid access cookie + `X-CSRF-Token` header + PostgreSQL multi-worker `change_password` rate limit.
- **Request Body:** `{ "currentPassword": "...", "newPassword": "..." }`
- **Response (`200 OK`):** `{ "changed": true, "revokedOtherSessions": 1, "sessionExpiresAt": "2026-12-20T10:30:00Z" }` + rotated `Set-Cookie` headers.
- **Errors:** `401 INVALID_CREDENTIALS`, `403 CSRF_TOKEN_INVALID`, `422 VALIDATION_ERROR`, `429 RATE_LIMITED`.

### `GET /api/v1/auth/me`
- **Purpose:** Return authenticated user profile and active organization/workspace memberships so the SPA can hydrate session state without reading cookies or `localStorage`.
- **Auth:** Valid access cookie (`norus_access_token` with non-revoked `sid`).
- **Response (`200 OK`):**
  ```json
  {
    "user": { "id": "uuid", "email": "ananya@deshmukhca.example", "fullName": "CA Ananya Deshmukh", "isActive": true },
    "organizations": [
      { "id": "uuid", "name": "Deshmukh & Associates CA", "slug": "deshmukh-associates-ca", "firmType": "Chartered Accountancy Practice", "role": "ORG_OWNER" }
    ],
    "workspaces": [
      { "workspaceId": "uuid", "organizationId": "uuid", "name": "Deshmukh & Associates CA", "workspaceCode": "WS-DEFAULT-001", "role": "WORKSPACE_ADMIN" }
    ]
  }
  ```

---

## 3. Organizations & Workspaces Endpoints

### `GET /api/v1/organizations`
- **Purpose:** List organizations where the current user holds an active membership.
- **Auth:** Authenticated user.
- **Response (`200 OK`):** `{ "items": [{ "id": "uuid", "name": "...", "slug": "...", "firmType": "...", "primaryContactEmail": "...", "role": "ORG_OWNER", "isActive": true, "createdAt": "2026-11-17T10:30:00Z" }] }`.

### `POST /api/v1/organizations`
- **Purpose:** Create a new accounting firm or enterprise organization and assign creator as `ORG_OWNER`.
- **Auth:** Authenticated user + CSRF.
- **Request Body:** `{ "name": "...", "firmType": "...", "primaryContactEmail": "..." }`
- **Response (`201 Created`):** `OrganizationDto` (`id`, `name`, `slug`, `firmType`, `primaryContactEmail`, `role`, `isActive`, `createdAt`).

### `GET /api/v1/organizations/{organizationId}/memberships`
- **Purpose:** List organization members and roles.
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` of `{organizationId}`.
- **Response (`200 OK`):** `{ "items": [{ "id": "uuid", "organizationId": "uuid", "userId": "uuid", "email": "...", "fullName": "...", "role": "ORG_MEMBER", "status": "ACTIVE", "createdAt": "...", "updatedAt": "..." }] }`.

### `PATCH /api/v1/organizations/{organizationId}/memberships/{membershipId}`
- **Purpose:** Update organization member role (`ORG_OWNER`/`ORG_ADMIN`/`ORG_MEMBER`) or status (`ACTIVE`/`SUSPENDED`). Suspensions/role changes immediately revoke target sessions; sole active `ORG_OWNER` cannot be downgraded or suspended (`409 CANNOT_DOWNGRADE_LAST_ORG_OWNER`). Suspending an organization member who is the sole active `WORKSPACE_ADMIN` of an active workspace is rejected (`409 CANNOT_ORPHAN_WORKSPACE_ADMIN`) until another workspace administrator is assigned.
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` (`ORG_OWNER` required to assign or alter `ORG_OWNER`) + CSRF.
- **Response (`200 OK`):** Updated `OrganizationMembershipDto`.

### `DELETE /api/v1/organizations/{organizationId}/memberships/{membershipId}`
- **Purpose:** Remove an organization member, cascade-remove their workspace memberships inside that organization, and revoke their sessions. Protects sole active `ORG_OWNER` (`409 CANNOT_DOWNGRADE_LAST_ORG_OWNER`) and rejects removal if the user is the sole active `WORKSPACE_ADMIN` of any active workspace (`409 CANNOT_ORPHAN_WORKSPACE_ADMIN`).
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` (`ORG_OWNER` required to remove `ORG_OWNER`) + CSRF.
- **Response (`204 No Content`)**

### `POST /api/v1/organizations/{organizationId}/invitations`
- **Purpose:** Issue an anti-enumeration invitation token (SHA-256 hashed at rest; raw `inviteToken` returned only once in the creation response). Does not disclose whether the invited email exists globally.
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` + CSRF.
- **Request Body:** `{ "email": "staff@deshmukhca.example", "role": "ORG_MEMBER" }`
- **Response (`201 Created`):** `OrganizationInvitationDto` (`id`, `organizationId`, `invitedEmail`, `role`, `status`, `expiresAt`, `createdAt`, and single-disclosure `inviteToken`).

### `GET /api/v1/organizations/{organizationId}/invitations`
- **Purpose:** List organization invitations (`inviteToken` is always `null`).
- **Auth:** `ORG_OWNER` or `ORG_ADMIN`.
- **Response (`200 OK`):** `{ "items": [{ "id": "uuid", "organizationId": "uuid", "invitedEmail": "staff@deshmukhca.example", "role": "ORG_MEMBER", "status": "PENDING", "expiresAt": "...", "createdAt": "...", "inviteToken": null }] }`.

### `DELETE /api/v1/organizations/{organizationId}/invitations/{invitationId}`
- **Purpose:** Revoke a pending invitation (`409 INVITATION_ALREADY_ACCEPTED` if already used).
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` + CSRF.
- **Response (`204 No Content`)**

### `POST /api/v1/organizations/invitations/accept`
- **Purpose:** Accept an active, unexpired organization invitation where the authenticated caller's account `email` matches `invitedEmail` (case-insensitive) and the caller supplies the single-use `inviteToken`. **Implementation note:** `users.email_verified_at` / automated email verification delivery is not currently implemented in this milestone; acceptance enforces authenticated session email matching plus possession of the single-use invitation token.
- **Auth:** Authenticated user + CSRF.
- **Request Body:** `{ "token": "..." }`
- **Response (`200 OK`):** Joined `OrganizationDto` (`id`, `name`, `slug`, `firmType`, `primaryContactEmail`, `role`, `isActive`, `createdAt`).
- **Errors:** `403 INVITATION_EMAIL_MISMATCH`, `404 INVITATION_NOT_FOUND`, `409 INVITATION_EXPIRED_OR_USED`.

### `GET /api/v1/workspaces`
- **Purpose:** List all active workspaces accessible to the authenticated user (requiring active `WorkspaceMembership`, `OrganizationMembership`, `Workspace`, and `Organization`; filterable by `organizationId`).
- **Auth:** Authenticated user.
- **Response (`200 OK`):** `{ "items": [{ "id": "uuid", "organizationId": "uuid", "name": "...", "workspaceCode": "...", "role": "REVIEWER", "isActive": true, "createdAt": "..." }] }`.

### `POST /api/v1/organizations/{organizationId}/workspaces`
- **Purpose:** Create a new client workspace + default `workspace_settings` (`requireHumanReview = true`).
- **Auth:** `ORG_OWNER` or `ORG_ADMIN` of `{organizationId}` + CSRF.
- **Request Body:** `{ "name": "...", "workspaceCode": "...", "legalEntityName": "...", "companyGstin": "..." }`
- **Response (`201 Created`):** `{ "workspace": { "id": "uuid", "organizationId": "uuid", "name": "...", "workspaceCode": "...", "isActive": true, "currentUserRole": "WORKSPACE_ADMIN", "createdAt": "..." }, "settings": { ... } }`.
- **Errors:** `409 WORKSPACE_CODE_EXISTS`, `422 HUMAN_REVIEW_CANNOT_BE_DISABLED`.

### `GET /api/v1/workspaces/{workspaceId}`
- **Purpose:** Fetch workspace metadata and caller's effective role.
- **Auth:** Any active workspace member holding an active organization membership.
- **Response (`200 OK`):** `WorkspaceDetailDto` (`id`, `organizationId`, `name`, `workspaceCode`, `isActive`, `currentUserRole`, `createdAt`).

### `GET /api/v1/workspaces/{workspaceId}/settings`
- **Purpose:** Retrieve `workspace_settings` (firm details, GST preferences, duplicate/mismatch toggles, rounding tolerance, notifications).
- **Auth:** Any active workspace member holding an active organization membership.
- **Response (`200 OK`):** Settings DTO matching `WorkspaceSettings` fields plus `roundingTolerance`.

### `PATCH /api/v1/workspaces/{workspaceId}/settings`
- **Purpose:** Update editable workspace settings. Backend rejects `requireHumanReview = false`, explicit JSON `null` on non-nullable fields, and invalid GSTIN/PAN/currency/tolerance values (`companyGstin` and `companyPan` remain nullable).
- **Auth:** `WORKSPACE_ADMIN` + CSRF.
- **Request Body:** Partial settings update (`legalEntityName`, `companyGstin`, `companyPan`, `enableDuplicateWarnings`, `autoFlagTaxMismatch`, `roundingTolerance`, `notifyFlaggedInvoices`, `notifyDailyDigest`, `notifyDuplicateAlerts`).
- **Response (`200 OK`):** Updated settings DTO (`requireHumanReview` always `true`).
- **Errors:** `422 HUMAN_REVIEW_CANNOT_BE_DISABLED`, `422 VALIDATION_ERROR`.

---

## 4. Users & Workspace Memberships Endpoints

### `GET /api/v1/workspaces/{workspaceId}/memberships`
- **Purpose:** List members and roles assigned to the workspace.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `VIEWER`.
- **Response (`200 OK`):** `{ "items": [{ "id": "uuid", "workspaceId": "uuid", "userId": "uuid", "email": "...", "fullName": "...", "role": "REVIEWER", "status": "ACTIVE", "createdAt": "...", "updatedAt": "..." }] }`.

### `POST /api/v1/workspaces/{workspaceId}/memberships`
- **Purpose:** Grant an active member of the parent organization access to the workspace with an explicit role. Users must first be onboarded into the organization via `POST /organizations/{organizationId}/invitations` + `/invitations/accept`. Returns one uniform `404` response for unknown emails, non-members, and suspended organization members to prevent global email enumeration.
- **Auth:** `WORKSPACE_ADMIN` + CSRF *(intentional strict workspace-level scoping; `ORG_ADMIN` does not implicitly bypass missing `WORKSPACE_ADMIN` membership unless also assigned to the workspace)*.
- **Request Body:** `{ "email": "staff@deshmukhca.example", "role": "REVIEWER" }`
- **Response (`201 Created`):** Membership DTO.
- **Errors:** `404 ORGANIZATION_MEMBER_NOT_FOUND`, `409 MEMBERSHIP_ALREADY_EXISTS`.

### `PATCH /api/v1/workspaces/{workspaceId}/memberships/{membershipId}`
- **Purpose:** Update a member's `role` or `status` (`ACTIVE` / `SUSPENDED`) and immediately revoke active sessions for the target user if suspended or downgraded/changed *(user-wide session revocation ensures immediate access/claim refresh)*.
- **Auth:** `WORKSPACE_ADMIN` + CSRF.
- **Request Body:** `{ "role": "VIEWER", "status": "ACTIVE" }`
- **Response (`200 OK`):** Updated membership DTO.
- **Errors:** `409 CANNOT_DOWNGRADE_LAST_ADMIN`.

### `DELETE /api/v1/workspaces/{workspaceId}/memberships/{membershipId}`
- **Purpose:** Remove user access to the workspace (revokes target user sessions and prevents removing the sole remaining `WORKSPACE_ADMIN`).
- **Auth:** `WORKSPACE_ADMIN` + CSRF.
- **Response (`204 No Content`)**

---

## 5. Suppliers Endpoints

### `GET /api/v1/workspaces/{workspaceId}/suppliers`
- **Purpose:** Search/filter workspace suppliers with SQL-aggregated `totalInvoices`, `totalValue`, and `lastInvoiceDate` (excluding soft-deleted invoices where `deleted_at IS NOT NULL`).
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** `search`, `status` (`VERIFIED|NEEDS_VERIFICATION|FLAGGED`), `page` (`>= 1`, default `1`), `pageSize` (`1..100`, default `25`).
- **Response (`200 OK`):** `{ "items": [SupplierSummaryDto...], "total": 6, "page": 1, "pageSize": 25 }`.
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `422 VALIDATION_ERROR`.

### `POST /api/v1/workspaces/{workspaceId}/suppliers`
- **Purpose:** Create a workspace-scoped supplier master record with server-side `normalizedName` (trimmed, collapsed whitespace, lowercased), validated GSTIN/PAN/stateCode/email, and compliance `audit_events` entry.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` + CSRF (`Origin`/`Referer` + `X-CSRF-Token`).
- **Request Body:** `{ "name": "...", "gstin": "27AABCA4821M1Z4", "pan": "AABCA4821M", "stateCode": "27", "stateName": "Maharashtra", "category": "...", "email": "...", "status": "NEEDS_VERIFICATION" }`.
- **Response (`201 Created`):** `SupplierDto` (`normalizedName` computed server-side).
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `409 SUPPLIER_NAME_EXISTS`, `409 SUPPLIER_GSTIN_EXISTS`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/suppliers/{supplierId}`
- **Purpose:** Retrieve workspace-scoped supplier details and invoice aggregates (`totalInvoices`, `totalValue`, `lastInvoiceDate` excluding soft-deleted invoices). Foreign-workspace `supplierId`s return `404`.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Response (`200 OK`):** `SupplierSummaryDto`.
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `404 SUPPLIER_NOT_FOUND`.

### `PATCH /api/v1/workspaces/{workspaceId}/suppliers/{supplierId}`
- **Purpose:** Partially update mutable supplier fields (`name`, `gstin`, `pan`, `stateCode`, `stateName`, `category`, `email`, `status`), recalculate `normalizedName` when `name` changes, reject immutable keys (`id`, `workspaceId`, `normalizedName`, timestamps) via `extra="forbid"`, and emit an `audit_events` entry.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` + CSRF (`Origin`/`Referer` + `X-CSRF-Token`).
- **Response (`200 OK`):** Updated `SupplierDto`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `404 SUPPLIER_NOT_FOUND`, `409 SUPPLIER_NAME_EXISTS`, `409 SUPPLIER_GSTIN_EXISTS`, `422 VALIDATION_ERROR`.

---

## 6. Documents & Invoices Endpoints

### `POST /api/v1/workspaces/{workspaceId}/documents`
- **Purpose:** Enforce an ASGI-level `16 MiB` (`16,777,216` bytes: `15 MB` file cap + `1 MiB` multipart overhead) request-body limit before multipart parsing (rejecting both oversized `Content-Length` headers and chunked/unannounced streams exceeding the limit with `413 FILE_TOO_LARGE`), reject embedded NUL (`\x00`) bytes in optional `supplierName`/`invoiceNumber` form fields (`422 VALIDATION_ERROR`), stream and validate a PDF/PNG/JPEG/WEBP invoice file (`multipart/form-data`) in bounded `<= 64 KB` chunks up to `15 MB` (`15,728,640` bytes), verify extension + declared MIME + binary magic-byte signature (`%PDF-`, PNG, JPEG, WEBP), sanitize filename metadata, compute `sha256Checksum`, persist via `DocumentStorage` (`LocalFilesystemStorage` rooted at `DOCUMENT_STORAGE_ROOT` with server-generated UUID storage keys and canonical path containment), persist the `documents` row (`scanStatus = "PENDING"`, with PostgreSQL check constraint permitting `'PENDING' | 'CLEAN' | 'INFECTED' | 'FAILED' | 'SKIPPED_DEV'`), optionally stage a linked `PENDING_REVIEW` draft `invoices` row (`createDraftInvoice = true` default), and emit a `document.uploaded` audit event. Database rollback triggers best-effort storage cleanup.
- **Malware Scanning Note:** Automated antivirus daemon integration (e.g., ClamAV / async scan worker) is deferred to a subsequent task. Uploaded documents are recorded as `scanStatus = "PENDING"` and strictly blocked from content streaming until explicitly verified `CLEAN`.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER` + CSRF (`Origin`/`Referer` + `X-CSRF-Token`).
- **Request (`multipart/form-data`):**
  - `file`: binary (PDF, PNG, JPEG, or WEBP; max `15,728,640` bytes / 15 MB within `16,777,216`-byte request limit)
  - `supplierName`: optional string (`max_length=240`, no NUL characters; used for draft invoice `supplierNameSnapshot`)
  - `invoiceNumber`: optional string (`max_length=100`, no NUL characters; used for draft invoice `invoiceNumber`)
  - `createDraftInvoice`: boolean (default `true`)
- **Response (`201 Created`):** `{ "document": { "id": "uuid", "workspaceId": "uuid", "uploadedByUserId": "uuid", "originalFilename": "invoice.pdf", "mimeType": "application/pdf", "byteSize": 102400, "sha256Checksum": "64-hex...", "pageCount": 1, "scanStatus": "PENDING", "createdAt": "..." }, "invoiceId": "uuid-or-null" }` *(internal `storageKey` and filesystem paths are never returned)*.
- **Errors:** `400 VALIDATION_ERROR`, `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `413 FILE_TOO_LARGE`, `415 UNSUPPORTED_MEDIA_TYPE`, `422 EMPTY_FILE`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/documents/{documentId}/content`
- **Purpose:** Stream a verified `CLEAN` document safely from `DocumentStorage` to authorized active members of `{workspaceId}`. **Strictly requires `scanStatus == "CLEAN"`** in all environments (`INFECTED` returns `403 DOCUMENT_INFECTED`; `PENDING`, `SKIPPED_DEV`, and `FAILED` return `409 DOCUMENT_SCAN_NOT_CLEAN`).
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** `download=true|false` (default `false`; controls `Content-Disposition: inline|attachment` using sanitized filename metadata).
- **Response (`200 OK`):** Bounded `<= 64 KB` binary stream with server-verified `Content-Type`, `Content-Length`, `Content-Disposition`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`, and **`Content-Security-Policy: sandbox`** when serving `application/pdf` inline (`download=false`). *Note: CSP sandboxing is defense-in-depth for browser rendering and does not replace antivirus scanning or PDF sanitization.*
- **Errors:** `401 UNAUTHENTICATED`, `403 DOCUMENT_INFECTED`, `404 WORKSPACE_NOT_FOUND`, `404 DOCUMENT_NOT_FOUND`, `404 DOCUMENT_CONTENT_NOT_FOUND`, `409 DOCUMENT_SCAN_NOT_CLEAN`.

### `GET /api/v1/workspaces/{workspaceId}/invoices`
- **Purpose:** Search, filter, sort, and paginate active (non-soft-deleted) workspace invoices without N+1 queries.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:**
  - `search` (escaped `ILIKE` match on `invoiceNumber`, `normalizedInvoiceNumber`, `supplierName`, `supplierGstin`, `buyerName`, `buyerGstin`)
  - `status` (`PENDING_REVIEW|VERIFIED|FLAGGED`)
  - `taxType` (`INTRA_STATE|INTER_STATE`)
  - `supplierId` (`UUID`), `documentId` (`UUID`)
  - `reconciliationStatus` (`MATCHED|WITHIN_ROUNDING_TOLERANCE|VARIANCE_DETECTED|PENDING_INPUT`)
  - `lineItemReconciliationStatus` (`NO_LINE_ITEMS|MATCHED|VARIANCE_WARNING`)
  - `financialYear` (`YYYY-YY` or `YYYY-YYYY`, Indian April–March FY filter)
  - `dateFrom`, `dateTo` (`YYYY-MM-DD`; rejects `dateFrom > dateTo` with `422`)
  - `sortBy` (`invoiceNumber|supplierName|invoiceDate|totalAmount|taxAmount|status|uploadDate`, default `uploadDate`)
  - `sortDir` (`asc|desc`, default `desc`), `page` (`>= 1`), `pageSize` (`1..100`)
- **Response (`200 OK`):** `{ "items": [InvoiceSummaryDto...], "total": 24, "page": 1, "pageSize": 25 }`.

### `POST /api/v1/workspaces/{workspaceId}/invoices`
- **Purpose:** Create a new `PENDING_REVIEW` invoice record manually or linked to an existing workspace `supplierId`/`documentId`. Strictly enforces `extra="forbid"` so callers cannot pass `status: "VERIFIED"` or verification actor fields, validates linked workspace ownership (`404` on foreign UUIDs) and document scan status (`409 DOCUMENT_INFECTED` / `409 DOCUMENT_SCAN_FAILED`), runs fixed-point `Decimal` GST & line-item reconciliation without ever rejecting arithmetic variance, checks advisory duplicates (when `WorkspaceSettings.enableDuplicateWarnings` is enabled), and emits `invoice.created` audit event.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER` (`UPLOADER` cannot mark `fieldVerifications[].status = "VERIFIED"`) + CSRF.
- **Request Body:** Optional `supplierId`/`documentId`, supplier/buyer snapshots (`supplierName`, `supplierGstin`, `buyerName`, `buyerGstin`, `placeOfSupplyCode`, `placeOfSupplyName`), `invoiceNumber`, `invoiceDate`, `dueDate`, `uploadDate`, `currency`, `isReverseCharge`, `sourceType`, `taxableAmount`, `discountAmount`, `discountMode`, `cgstAmount`, `sgstAmount`, `igstAmount`, `cessAmount`, `freightAmount`, `otherChargesAmount`, `roundOffAmount`, `totalAmount`, `reviewerNote`, `lineItems[]`, `fieldVerifications[]`.
- **Response (`201 Created`):** Full `InvoiceDetailDto` including `taxAmount`, `financialYear`, `taxType`, server-computed `reconciliation` summary (`discrepancies[]`), `duplicateMatches[]`, sanitized `document` descriptor, `lineItems[]`, and `fieldVerifications[]`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `404 SUPPLIER_NOT_FOUND`, `404 DOCUMENT_NOT_FOUND`, `409 DOCUMENT_INFECTED`, `409 DOCUMENT_SCAN_FAILED`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}`
- **Purpose:** Retrieve complete active workspace invoice details: header amounts, buyer/supplier snapshots, `lineItems[]`, `fieldVerifications[]`, chronologically sorted `reviewFlags[]`, structured `reconciliation` (`computedExpectedTotal`, `varianceAmount`, `discrepancies[]`), dynamic `duplicateMatches[]`, `openFlagCount`, and sanitized `document` preview descriptor (never exposing `storageKey`). Returns `404 INVOICE_NOT_FOUND` for soft-deleted or foreign-workspace UUIDs.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Response (`200 OK`):** Complete `InvoiceDetailDto`.

### `PATCH /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}`
- **Purpose:** Save reviewer/uploader edits to invoice fields, replace `lineItems[]`, upsert `fieldVerifications[]`, or update `reviewerNote` under a row lock (`FOR UPDATE`). Recalculates `normalizedInvoiceNumber`, `reconciliation` summary, and advisory `duplicateWarning`/`duplicateMatches`. Rejects editing `VERIFIED` invoices (`409 VERIFIED_INVOICE_LOCKED`), restricts `UPLOADER` to `PENDING_REVIEW` invoices only (`403 FORBIDDEN_ROLE` on `FLAGGED` or `VERIFIED` field statuses), never rejects due to arithmetic variance, and records both a `ReviewAction(actionType="SAVE_EDITS")` ledger entry and an `invoice.updated` audit event.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` (or `UPLOADER` while `status == 'PENDING_REVIEW'`) + CSRF.
- **Response (`200 OK`):** Updated `InvoiceDetailDto`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 INVOICE_NOT_FOUND`, `404 SUPPLIER_NOT_FOUND`, `404 DOCUMENT_NOT_FOUND`, `409 DOCUMENT_INFECTED`, `409 DOCUMENT_SCAN_FAILED`, `409 VERIFIED_INVOICE_LOCKED`, `422 VALIDATION_ERROR`.

### `DELETE /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}`
- **Purpose:** Soft-delete (`deleted_at`, `deleted_by_user_id`, `deletion_reason`) an unverified `PENDING_REVIEW` or `FLAGGED` invoice while **preserving all `invoice_line_items`, `invoice_field_verifications`, `invoice_review_flags`, `review_actions`, and `audit_events` history**, and emitting an `invoice.soft_deleted` audit event. **Never** permits deletion of `VERIFIED` invoices (`409 CANNOT_DELETE_VERIFIED_INVOICE`).
- **Auth:** `WORKSPACE_ADMIN` only + CSRF.
- **Request Body (Optional):** `{ "deletionReason": "Duplicate test scan uploaded by mistake" }`
- **Response (`204 No Content`)**
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 INVOICE_NOT_FOUND`, `409 CANNOT_DELETE_VERIFIED_INVOICE`.

---

## 7. Invoice Review & Flag Endpoints

### `POST /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}/verify`
- **Purpose:** Mandatory human sign-off transitioning an unverified invoice to `VERIFIED` under a `FOR UPDATE` row lock. Server sets `verifiedByUserId` and `verifiedAt` strictly from the authenticated actor and UTC clock (`extra="forbid"` blocks client tampering). Verifies required invoice fields (no placeholder supplier/draft number/missing date/zero-pending total) and requires any tracked `fieldVerifications` (or submitted `fieldVerifications` with `status: "VERIFIED"`) to be `VERIFIED`. Recomputes GST/line-item reconciliation before sign-off and records an immutable `ReviewAction` (`MARK_VERIFIED` or `VERIFY_WITH_VARIANCE`) plus `invoice.verified` audit event. If `resolveOpenFlags` is `true`, atomically resolves all `OPEN` flags with `flagResolutionNote` (or `confirmationNote`) and logs `RESOLVE_FLAG` actions first.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` only (`UPLOADER` and `VIEWER` forbidden with `403`) + CSRF (`Origin`/`Referer` + `X-CSRF-Token`).
- **Request Body:**
  ```json
  {
    "confirmVarianceAcknowledgment": true,
    "confirmationNote": "Confirmed ₹1,000.00 un-itemized pallet surcharge on scanned copy.",
    "resolveOpenFlags": true,
    "flagResolutionNote": "Verified GSTIN against portal printout.",
    "fieldVerifications": [
      { "fieldKey": "totalAmount", "status": "VERIFIED", "sourcePage": 1 }
    ]
  }
  ```
- **Response (`200 OK`):** Updated `InvoiceDetailDto` (`status: "VERIFIED"`, `verifiedByUserId`, `verifiedAt`, `reviewFlags[]`).
- **Errors:**
  - `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `404 INVOICE_NOT_FOUND`
  - `409 INVOICE_ALREADY_VERIFIED`
  - `409 UNRESOLVED_REVIEW_FLAGS` (when `OPEN` flags exist and `resolveOpenFlags` is `false`)
  - `409 MISSING_REQUIRED_FIELD_VERIFICATION` (missing mandatory invoice fields or unverified `fieldVerifications`)
  - `409 VARIANCE_ACKNOWLEDGMENT_REQUIRED` (returned whenever header `abs(varianceAmount) > roundingTolerance` **or** `lineItemReconciliationStatus == "VARIANCE_WARNING"` and `confirmVarianceAcknowledgment` is `false` or `confirmationNote` is blank)
  - `422 INVALID_FLAG_RESOLUTION`, `422 INVALID_FIELD_VERIFICATION_STATUS`, `422 HUMAN_REVIEW_CANNOT_BE_DISABLED`, `422 VALIDATION_ERROR`.

### `POST /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}/flag`
- **Purpose:** Hold an active invoice (`status = 'FLAGGED'`, clearing `verifiedByUserId`/`verifiedAt` if previously verified), create an `OPEN` `invoice_review_flags` row, optionally mark a referenced `fieldKey` in `invoice_field_verifications` as `FLAGGED`, and atomically record an immutable `ReviewAction` (`FLAG_INVOICE`) and `invoice.flagged` audit event.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` + CSRF.
- **Request Body:**
  ```json
  {
    "flagCategory": "ARITHMETIC_MISMATCH",
    "reasonText": "Tax / total arithmetic mismatch — Freight omitted from GST base",
    "fieldKey": "totalAmount"
  }
  ```
  *(Accepted `flagCategory` values: `ARITHMETIC_MISMATCH`, `DUPLICATE_SUSPICION`, `GSTIN_ISSUE`, `HSN_RATE_MISMATCH`, `MISSING_PO_GRN`, `FIELD_DISCREPANCY`, `CUSTOM`.)*
- **Response (`200 OK`):** Updated `InvoiceDetailDto` with chronologically ordered `reviewFlags[]`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 INVOICE_NOT_FOUND`, `422 EMPTY_FLAG_REASON` (blank/whitespace `reasonText`), `422 VALIDATION_ERROR`.

### `POST /api/v1/workspaces/{workspaceId}/flags/{flagId}/resolve`
- **Purpose:** Mark an `OPEN` workspace review flag as `RESOLVED` or `DISMISSED` with a mandatory non-blank `resolutionNote` under canonical `Invoice -> InvoiceReviewFlag` `FOR UPDATE` lock ordering. Transitions invoice status back to `PENDING_REVIEW` only if `remainingOpenFlags == 0`, `invoice.status == 'FLAGGED'`, and `reopenToPending == true` (default `true`). Preserves all historical flags and records `ReviewAction` (`RESOLVE_FLAG`) + `invoice.flag_resolved` audit event.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` + CSRF.
- **Request Body:** `{ "resolutionStatus": "RESOLVED", "resolutionNote": "...", "reopenToPending": true }`
- **Response (`200 OK`):** `{ "flag": InvoiceReviewFlagDto, "invoiceId": "uuid", "invoiceStatus": "PENDING_REVIEW", "openFlagCount": 0 }`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 FLAG_NOT_FOUND`, `404 INVOICE_NOT_FOUND`, `409 FLAG_ALREADY_RESOLVED`, `422 INVALID_FLAG_RESOLUTION`, `422 VALIDATION_ERROR`.

### `POST /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}/reopen`
- **Purpose:** Reopen a `VERIFIED` (or flag-cleared `FLAGGED`) invoice back to `PENDING_REVIEW` (`verifiedByUserId = null`, `verifiedAt = null`), unlocking edits while preserving all prior `review_flags`, `review_actions`, and `audit_events` and appending `ReviewAction(actionType="REOPEN_PENDING")` + `invoice.reopened` audit event. Rejects invoices already in `PENDING_REVIEW` (`409 INVALID_INVOICE_STATE_TRANSITION`) or `FLAGGED` with remaining `OPEN` flags (`409 UNRESOLVED_REVIEW_FLAGS`).
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER` + CSRF.
- **Request Body:** `{ "reason": "Supplier issued credit note / revised GSTIN" }`
- **Response (`200 OK`):** Updated `InvoiceDetailDto`.
- **Errors:** `401 UNAUTHENTICATED`, `403 CSRF_TOKEN_INVALID`, `403 FORBIDDEN_ROLE`, `404 INVOICE_NOT_FOUND`, `409 INVALID_INVOICE_STATE_TRANSITION`, `409 UNRESOLVED_REVIEW_FLAGS`, `422 REOPEN_REASON_REQUIRED`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/invoices/{invoiceId}/review-history`
- **Purpose:** Return chronological (`order=asc|desc`, default `asc`), paginated immutable `review_actions[]`, all `reviewFlags[]`, and sanitized invoice `auditEvents[]` (`ipAddress` is omitted). Remains readable within the authorized workspace even after an unverified invoice is soft-deleted, while rejecting foreign-workspace UUIDs with `404`.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** `order` (`asc|desc`, default `asc`), `page` (`>= 1`, default `1`), `pageSize` (`1..100`, default `50`).
- **Response (`200 OK`):** `{ "invoiceId": "uuid", "status": "PENDING_REVIEW", "actions": [ReviewActionDto...], "flags": [InvoiceReviewFlagDto...], "auditEvents": [ReviewAuditEventDto...], "totalActions": 5, "totalFlags": 2, "totalAuditEvents": 5, "page": 1, "pageSize": 50 }`.
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `404 INVOICE_NOT_FOUND`, `422 VALIDATION_ERROR`.

---

## 8. Reports & Exports Endpoints

### `GET /api/v1/workspaces/{workspaceId}/reports/summary`
- **Purpose:** Compute live workspace KPIs and exact `Decimal` GST totals across active (non-soft-deleted) invoices using direct SQL aggregations (with a separate `OPEN` flag count query to avoid join fan-out double counting).
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** Optional `dateFrom`, `dateTo` (`YYYY-MM-DD`, filtering `invoiceDate`; rejects `dateFrom > dateTo` with `422 VALIDATION_ERROR`), optional `currency` (3-char ISO code).
- **Mixed-Currency Guard:** Returns `409 MIXED_CURRENCY_NOT_SUPPORTED` if matching workspace invoices span multiple currencies and no `currency` filter is supplied.
- **Response (`200 OK`):** `ReportSummaryResponse` (`workspaceId`, `currency`, `dateFrom`, `dateTo`, `totalInvoices`, `pendingCount`, `verifiedCount`, `flaggedCount`, `verificationRatePercent`, 2-decimal string totals `pendingValue`, `verifiedValue`, `flaggedValue`, `totalTaxableValue`, `totalCgst`, `totalSgst`, `totalIgst`, `totalCess`, `totalGst`, `totalInvoiceValue`, `openFlagCount`, `outstandingReviewCount`, `varianceInvoiceCount`, `isStatutoryFilingReport: false`, and non-statutory operational `disclaimer`).
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `409 MIXED_CURRENCY_NOT_SUPPORTED`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/reports/monthly-trend`
- **Purpose:** Return chronological zero-filled monthly invoice counts and `Decimal` values derived dynamically via PostgreSQL `DATE_TRUNC('month', invoice_date)`.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** `window=6m|12m|all` (default `6m`), optional `currency` (3-char ISO code).
- **Mixed-Currency Guard:** Returns `409 MIXED_CURRENCY_NOT_SUPPORTED` if matching dated/workspace invoices span multiple currencies without a `currency` filter.
- **Response (`200 OK`):** `{ "workspaceId": "uuid", "window": "6m", "currency": "INR", "buckets": [{ "monthKey": "2026-11", "label": "Nov 26", "totalCount": 3, "verifiedCount": 2, "pendingCount": 1, "flaggedCount": 0, "totalValue": "345000.00", "totalTaxableValue": "292372.88", "totalGst": "52627.12" }], "excludedCount": 0, "outOfWindowCount": 0 }` (`excludedCount` counts undated active invoices; `outOfWindowCount` counts dated invoices older than the selected `6m`/`12m` window).
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `409 MIXED_CURRENCY_NOT_SUPPORTED`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/reports/exceptions`
- **Purpose:** List paginated active exception invoices (`status == 'FLAGGED'` or unresolved `reconciliationStatus == 'VARIANCE_DETECTED'` or `lineItemReconciliationStatus == 'VARIANCE_WARNING'`) with batched `OPEN` review flags and latest `ReviewAction` snippets (zero N+1 queries).
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `UPLOADER`, `VIEWER`.
- **Query Params:** Optional `search` (`ILIKE` on invoice number, supplier name, GSTIN), `status` (`PENDING_REVIEW|VERIFIED|FLAGGED`), `flagCategory` (`ARITHMETIC_MISMATCH|DUPLICATE_SUSPICION|GSTIN_ISSUE|HSN_RATE_MISMATCH|MISSING_PO_GRN|FIELD_DISCREPANCY|CUSTOM`), `reconciliationStatus` (`MATCHED|WITHIN_ROUNDING_TOLERANCE|VARIANCE_DETECTED|PENDING_INPUT`), `dateFrom`, `dateTo` (`dateFrom > dateTo` -> `422`), `page` (`>= 1`, default `1`), `pageSize` (`1..100`, default `25`).
- **Response (`200 OK`):** `{ "items": [{ "invoiceId": "uuid", "workspaceId": "uuid", "supplierId": "uuid", "invoiceNumber": "...", "supplierName": "...", "supplierGstin": "...", "invoiceDate": "2026-11-16", "uploadDate": "2026-11-17", "currency": "INR", "totalAmount": "55870.00", "varianceAmount": "1000.00", "lineItemVarianceAmount": null, "status": "FLAGGED", "reconciliationStatus": "VARIANCE_DETECTED", "lineItemReconciliationStatus": "NO_LINE_ITEMS", "duplicateWarning": null, "openFlagCount": 1, "openFlags": [{ "id": "uuid", "flagCategory": "ARITHMETIC_MISMATCH", "reasonText": "...", "createdByName": "CA Ananya Deshmukh", "createdAt": "..." }], "lastAction": { "id": "uuid", "actionType": "FLAG_INVOICE", "actorDisplayName": "CA Ananya Deshmukh", "comment": "...", "createdAt": "..." }, "updatedAt": "..." }], "total": 4, "page": 1, "pageSize": 25 }`.
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `422 VALIDATION_ERROR`.

### `GET /api/v1/workspaces/{workspaceId}/reports/export.csv`
- **Purpose:** Stream an RFC-4180 UTF-8 CSV invoice register (`yield_per(500)`) with server-side whitespace/control-char-aware CSV formula-injection neutralization (prepending `'` before payloads whose stripped/raw start is `=`, `+`, `-`, `@`, `\t`, `\r`, or `\n` while preserving signed numeric `Decimal` amounts like `"-120.00"`), including `Due Date`, `Verified At`, and `Verified By` (`User.full_name`), enforcing `MAX_CSV_EXPORT_ROWS = 10,000`, and recording a `report.csv_exported` `audit_events` entry before streaming begins.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `VIEWER` (`UPLOADER` forbidden with `403 FORBIDDEN_ROLE`).
- **Query Params:** Optional `status` (`PENDING_REVIEW|VERIFIED|FLAGGED`), `dateFrom`, `dateTo` (`dateFrom > dateTo` -> `422`), `currency` (3-char ISO code).
- **Response (`200 OK`):** `text/csv; charset=utf-8` with `Content-Disposition: attachment; filename="norus-billwise-report-YYYY-MM-DD.csv"`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`.
- **Errors:** `401 UNAUTHENTICATED`, `403 FORBIDDEN_ROLE`, `404 WORKSPACE_NOT_FOUND`, `422 EXPORT_ROW_LIMIT_EXCEEDED`, `422 VALIDATION_ERROR`.

---

## 9. Audit History Endpoints

### `GET /api/v1/workspaces/{workspaceId}/audit-events`
- **Purpose:** Retrieve chronological append-only workspace activity and compliance events (including soft-delete and auth/security events) ordered deterministically by `created_at DESC, id DESC`. Write methods (`POST`, `PUT`, `PATCH`, `DELETE`) are not exposed and return `405 Method Not Allowed`.
- **Auth:** `WORKSPACE_ADMIN`, `REVIEWER`, `VIEWER` (`UPLOADER` restricted to `actorUserId == currentUser.id`).
- **Query Params:** `entityType`, `entityId`, `eventType`, `actorUserId`, `dateFrom`, `dateTo` (`dateFrom > dateTo` -> `422 VALIDATION_ERROR`), `page` (`>= 1`, default `1`), `pageSize` (`1..100`, default `25`).
- **Response (`200 OK`):** *(Note: internal `ipAddress` is omitted from API responses.)*
  ```json
  {
    "items": [
      {
        "id": "uuid",
        "organizationId": "uuid",
        "workspaceId": "uuid",
        "actorUserId": "uuid",
        "actorDisplayName": "CA Ananya Deshmukh",
        "eventType": "invoice.verified",
        "entityType": "invoice",
        "entityId": "uuid",
        "summary": "Marked invoice as Verified after human confirmation of 1,000.00 variance",
        "tone": "success",
        "metadata": {},
        "createdAt": "2026-11-16T10:30:00Z"
      }
    ],
    "total": 42,
    "page": 1,
    "pageSize": 25
  }
  ```
- **Errors:** `401 UNAUTHENTICATED`, `404 WORKSPACE_NOT_FOUND`, `405 METHOD_NOT_ALLOWED`, `422 VALIDATION_ERROR`.
