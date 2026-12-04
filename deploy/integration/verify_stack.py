#!/usr/bin/env python3
"""Repeatable isolated integration verification against the live Docker Compose stack.

Verifies the real Nginx -> FastAPI -> PostgreSQL 16 -> ClamAV -> MinIO S3 pipeline
using strictly synthetic test records and test documents (never real customer data).
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import subprocess
import sys
import uuid
import urllib.error
import urllib.request
from typing import Any

MINIMAL_CLEAN_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
    b"xref\n0 4\n0000000000 65535 f \n"
    b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n190\n%%EOF\n"
)


class _SessionHttpClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookie_jar)
        )

    def get_cookie(self, name: str) -> str | None:
        for cookie in self.cookie_jar:
            if cookie.name == name:
                return cookie.value
        return None

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
        include_csrf: bool = False,
    ) -> tuple[int, dict[str, str], bytes]:
        req_headers: dict[str, str] = {"Origin": self.base_url}
        if headers:
            req_headers.update(headers)
        if include_csrf:
            csrf = self.get_cookie("norus_csrf_token")
            if csrf:
                req_headers["X-CSRF-Token"] = csrf

        data = raw_body
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"

        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=req_headers,
            method=method.upper(),
        )
        try:
            with self.opener.open(req, timeout=20) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _build_multipart_pdf(
    *,
    filename: str,
    file_bytes: bytes,
    fields: dict[str, str],
) -> tuple[str, bytes]:
    boundary = f"----NorusBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    chunks.append(
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/pdf\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return f"multipart/form-data; boundary={boundary}", b"".join(chunks)


def _issue_pilot_token_via_docker(
    *,
    compose_file: str,
    email: str,
    org_name: str,
) -> str:
    cmd = [
        "docker",
        "compose",
        "-f",
        compose_file,
        "exec",
        "-T",
        "backend",
        "python",
        "-m",
        "app.maintenance",
        "create-pilot-invite",
        "--email",
        email,
        "--organization-name",
        org_name,
        "--issued-by",
        "live-integration-runner",
    ]
    out = subprocess.check_output(cmd, text=True)
    return str(json.loads(out)["token"])


def _verify_live_clamd_eicar_via_docker(*, compose_file: str) -> None:
    script = (
        "from app.core.config import get_settings; "
        "from app.services.scanner_service import build_document_scanner; "
        "scanner = build_document_scanner(get_settings()); "
        "eicar = b'X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*'; "
        "res = scanner.scan_stream(iter([eicar])); "
        "assert res.verdict == 'INFECTED', f'Unexpected verdict: {res}'; "
        "print('EICAR_REJECTED_OK')"
    )
    cmd = [
        "docker",
        "compose",
        "-f",
        compose_file,
        "exec",
        "-T",
        "backend",
        "python",
        "-c",
        script,
    ]
    out = subprocess.check_output(cmd, text=True).strip()
    assert "EICAR_REJECTED_OK" in out, out


def _verify_ops_health_summary_via_docker(*, compose_file: str) -> None:
    cmd = [
        "docker",
        "compose",
        "-f",
        compose_file,
        "exec",
        "-T",
        "backend",
        "python",
        "-m",
        "app.maintenance",
        "ops-health-summary",
    ]
    out = subprocess.check_output(cmd, text=True)
    payload = json.loads(out)
    assert payload.get("command") == "ops-health-summary", payload
    assert payload.get("healthy") is True, payload
    assert payload.get("database") == "connected", payload
    assert payload.get("storage") == "accessible", payload
    assert payload.get("scanner") in {"connected", "stub"}, payload


def run_verification(
    *,
    base_url: str,
    compose_file: str,
    pilot_token: str | None,
    pilot_email: str | None,
    verify_clamav_eicar: bool,
    verify_ops_summary: bool,
) -> None:
    client = _SessionHttpClient(base_url)

    # 1. Nginx SPA static + CSP / X-Frame-Options DENY
    status, headers, html_body = client.request("GET", "/")
    assert status == 200, f"SPA GET / returned {status}"
    assert b"NORUS BILLWISE" in html_body
    assert headers.get("x-content-type-options") == "nosniff"
    assert headers.get("x-frame-options") == "DENY"
    assert "frame-ancestors 'none'" in headers.get("content-security-policy", "")

    # 2. Liveness & readiness through Nginx proxy + Request ID forwarding
    req_id = f"e2e-req-{uuid.uuid4().hex[:12]}"
    status, headers, health_raw = client.request(
        "GET", "/api/v1/health", headers={"X-Request-ID": req_id}
    )
    assert status == 200, f"/health returned {status}"
    assert headers.get("x-request-id") == req_id
    assert json.loads(health_raw)["status"] == "ok"

    status, headers, ready_raw = client.request("GET", "/api/v1/ready")
    assert status == 200, f"/ready returned {status}: {ready_raw.decode('utf-8', 'replace')}"
    ready_json = json.loads(ready_raw)
    assert ready_json == {
        "status": "ready",
        "database": "connected",
        "scanner": "connected",
        "storage": "accessible",
        "detail": None,
    }, ready_json

    # 3. Open registration must be blocked in invite-only mode
    uid = uuid.uuid4().hex[:10]
    email = pilot_email or f"pilot.e2e.{uid}@example.invalid"
    org_name = f"Synthetic E2E Practice {uid}"

    status, _, blocked_raw = client.request(
        "POST",
        "/api/v1/auth/register",
        json_body={
            "email": email,
            "password": "SyntheticStrongPassword!2026",
            "fullName": "Synthetic Pilot CA",
            "organizationName": org_name,
        },
    )
    assert status == 403, f"Expected 403 without pilot invite, got {status}"
    assert json.loads(blocked_raw)["error"]["code"] == "PILOT_INVITE_REQUIRED"

    # 4. Issue pilot token (unless caller passed one) & register
    token = pilot_token or _issue_pilot_token_via_docker(
        compose_file=compose_file,
        email=email,
        org_name=org_name,
    )
    status, _, reg_raw = client.request(
        "POST",
        "/api/v1/auth/register",
        json_body={
            "email": email,
            "password": "SyntheticStrongPassword!2026",
            "fullName": "Synthetic Pilot CA",
            "organizationName": org_name,
            "pilotInviteToken": token,
        },
    )
    assert status == 201, f"Pilot registration failed ({status}): {reg_raw.decode('utf-8', 'replace')}"
    reg_json = json.loads(reg_raw)
    workspace_id = reg_json["workspace"]["workspaceId"]

    # Reuse must fail
    status, _, replay_raw = client.request(
        "POST",
        "/api/v1/auth/register",
        json_body={
            "email": email,
            "password": "SyntheticStrongPassword!2026",
            "fullName": "Replay Pilot CA",
            "organizationName": org_name,
            "pilotInviteToken": token,
        },
    )
    assert status == 403, f"Reused pilot token must fail 403, got {status}"

    # 5. Disallowed file upload / magic-byte mismatch rejection + clean PDF upload -> real ClamAV CLEAN -> MinIO private S3
    bad_ct, bad_body = _build_multipart_pdf(
        filename="disguised-invalid.pdf",
        file_bytes=b"NOT_A_PDF_MAGIC_HEADER_0123456789",
        fields={
            "supplierName": "Invalid Upload Test",
            "invoiceNumber": f"BAD-{uid.upper()}",
            "createDraftInvoice": "false",
        },
    )
    bad_status, _, bad_resp = client.request(
        "POST",
        f"/api/v1/workspaces/{workspace_id}/documents",
        raw_body=bad_body,
        headers={"Content-Type": bad_ct},
        include_csrf=True,
    )
    assert bad_status == 415, f"Expected 415 on invalid magic-byte PDF, got {bad_status}"
    assert json.loads(bad_resp)["error"]["code"] == "UNSUPPORTED_MEDIA_TYPE"

    content_type, multipart_body = _build_multipart_pdf(
        filename="synthetic-gst-invoice.pdf",
        file_bytes=MINIMAL_CLEAN_PDF,
        fields={
            "supplierName": "Synthetic Paper Supplies Pvt Ltd",
            "invoiceNumber": f"SYN-{uid.upper()}",
            "createDraftInvoice": "true",
        },
    )
    status, _, upload_raw = client.request(
        "POST",
        f"/api/v1/workspaces/{workspace_id}/documents",
        raw_body=multipart_body,
        headers={"Content-Type": content_type},
        include_csrf=True,
    )
    assert status == 201, f"Document upload failed ({status}): {upload_raw.decode('utf-8', 'replace')}"
    upload_json = json.loads(upload_raw)
    doc_id = upload_json["document"]["id"]
    invoice_id = upload_json["invoiceId"]
    assert upload_json["document"]["scanStatus"] == "CLEAN"

    status, headers, pdf_stream = client.request(
        "GET",
        f"/api/v1/workspaces/{workspace_id}/documents/{doc_id}/content",
    )
    assert status == 200, f"Document stream failed ({status})"
    assert pdf_stream == MINIMAL_CLEAN_PDF
    assert headers.get("x-frame-options") == "SAMEORIGIN"
    assert headers.get("content-security-policy") == "sandbox"
    assert headers.get("x-content-type-options") == "nosniff"

    # Cross-workspace isolation must return 404 for foreign workspace invoice/document access
    foreign_ws_id = uuid.uuid4()
    foreign_inv_status, _, foreign_inv_raw = client.request(
        "GET",
        f"/api/v1/workspaces/{foreign_ws_id}/invoices/{invoice_id}",
    )
    assert foreign_inv_status == 404, f"Expected 404 for foreign invoice access, got {foreign_inv_status}"
    assert json.loads(foreign_inv_raw)["error"]["code"] == "WORKSPACE_NOT_FOUND"

    foreign_doc_status, _, foreign_doc_raw = client.request(
        "GET",
        f"/api/v1/workspaces/{foreign_ws_id}/documents/{doc_id}/content",
    )
    assert foreign_doc_status == 404, f"Expected 404 for foreign doc access, got {foreign_doc_status}"
    assert json.loads(foreign_doc_raw)["error"]["code"] == "WORKSPACE_NOT_FOUND"

    # Missing X-CSRF-Token on state-changing PATCH must fail closed with 403 CSRF_TOKEN_INVALID
    no_csrf_status, _, no_csrf_raw = client.request(
        "PATCH",
        f"/api/v1/workspaces/{workspace_id}/invoices/{invoice_id}",
        json_body={"reviewerNote": "Should be rejected without CSRF."},
        include_csrf=False,
    )
    assert no_csrf_status == 403, f"Expected 403 when CSRF header missing, got {no_csrf_status}"
    assert json.loads(no_csrf_raw)["error"]["code"] == "CSRF_TOKEN_INVALID"

    # 6. Update synthetic invoice math, verify as human reviewer, confirm immutability, export CSV
    status, _, patch_raw = client.request(
        "PATCH",
        f"/api/v1/workspaces/{workspace_id}/invoices/{invoice_id}",
        json_body={
            "taxableAmount": "1000.00",
            "cgstAmount": "90.00",
            "sgstAmount": "90.00",
            "igstAmount": "0.00",
            "totalAmount": "1180.00",
        },
        include_csrf=True,
    )
    assert status == 200, f"Invoice patch failed ({status}): {patch_raw.decode('utf-8', 'replace')}"

    status, _, verify_raw = client.request(
        "POST",
        f"/api/v1/workspaces/{workspace_id}/invoices/{invoice_id}/verify",
        json_body={"confirmationNote": "Synthetic live integration check verified."},
        include_csrf=True,
    )
    assert status == 200, f"Invoice verify failed ({status}): {verify_raw.decode('utf-8', 'replace')}"
    assert json.loads(verify_raw)["status"] == "VERIFIED"

    # Verified invoice must reject edits with 409 VERIFIED_INVOICE_LOCKED
    locked_status, _, locked_raw = client.request(
        "PATCH",
        f"/api/v1/workspaces/{workspace_id}/invoices/{invoice_id}",
        json_body={"totalAmount": "1190.00"},
        include_csrf=True,
    )
    assert locked_status == 409, f"Expected 409 editing verified invoice, got {locked_status}"
    assert json.loads(locked_raw)["error"]["code"] == "VERIFIED_INVOICE_LOCKED"

    # Unauthenticated and foreign-workspace CSV export requests must fail closed
    unauth_client = _SessionHttpClient(base_url)
    unauth_status, _, unauth_raw = unauth_client.request(
        "GET",
        f"/api/v1/workspaces/{workspace_id}/reports/export.csv",
    )
    assert unauth_status == 401, f"Expected 401 for unauthenticated CSV export, got {unauth_status}"
    assert json.loads(unauth_raw)["error"]["code"] == "UNAUTHORIZED"

    foreign_status, _, foreign_raw = client.request(
        "GET",
        f"/api/v1/workspaces/{uuid.uuid4()}/reports/export.csv",
    )
    assert foreign_status == 404, f"Expected 404 for foreign workspace CSV export, got {foreign_status}"
    assert json.loads(foreign_raw)["error"]["code"] == "WORKSPACE_NOT_FOUND"

    status, headers, csv_raw = client.request(
        "GET",
        f"/api/v1/workspaces/{workspace_id}/reports/export.csv",
    )
    assert status == 200, f"CSV export failed ({status}): {csv_raw.decode('utf-8', 'replace')}"
    assert headers.get("content-type", "").startswith("text/csv"), headers
    assert "attachment;" in headers.get("content-disposition", ""), headers
    assert headers.get("x-content-type-options") == "nosniff", headers
    assert "no-store" in headers.get("cache-control", ""), headers
    assert f"SYN-{uid.upper()}".encode("utf-8") in csv_raw

    # 7. Verify logout invalidates active session cookies
    logout_status, _, _ = client.request("POST", "/api/v1/auth/logout", include_csrf=True)
    assert logout_status == 204, f"Expected 204 from /auth/logout, got {logout_status}"

    post_logout_status, _, post_logout_raw = client.request("GET", "/api/v1/auth/me")
    assert post_logout_status == 401, f"Expected 401 after logout, got {post_logout_status}"
    assert json.loads(post_logout_raw)["error"]["code"] == "UNAUTHORIZED"

    # 8. Confirm live clamd EICAR rejection and maintenance ops health summary CLI
    if verify_clamav_eicar:
        _verify_live_clamd_eicar_via_docker(compose_file=compose_file)
    if verify_ops_summary:
        _verify_ops_health_summary_via_docker(compose_file=compose_file)

    print(
        json.dumps(
            {
                "liveIntegrationVerification": "PASS",
                "baseUrl": base_url,
                "workspaceId": workspace_id,
                "documentId": doc_id,
                "invoiceId": invoice_id,
            },
            indent=2,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run live synthetic integration verification against NORUS BILLWISE Compose stack."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--compose-file", default="docker-compose.yml")
    parser.add_argument("--pilot-token", default=None)
    parser.add_argument("--pilot-email", default=None)
    parser.add_argument("--skip-clamav-eicar", action="store_true")
    parser.add_argument("--skip-ops-summary", action="store_true")
    args = parser.parse_args()

    run_verification(
        base_url=args.base_url,
        compose_file=args.compose_file,
        pilot_token=args.pilot_token,
        pilot_email=args.pilot_email,
        verify_clamav_eicar=not args.skip_clamav_eicar,
        verify_ops_summary=not args.skip_ops_summary,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
