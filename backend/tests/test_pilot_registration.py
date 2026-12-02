from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.maintenance import main as maintenance_main
from app.models.tenancy import Organization, PilotInvitation, User, Workspace, utc_now
from app.services.pilot_invite_service import create_pilot_invitation, revoke_pilot_invitations
from tests.conftest import TEST_JWT_SECRET
from tests.test_auth_and_tenancy import (  # noqa: F401
    db_session,
    make_client,
    pg_settings,
    pg_test_url,
)


def _invite_only_settings(pg_url: str) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=pg_url,
        jwt_secret_key=TEST_JWT_SECRET,
        cookie_secure=False,
        registration_mode="invite_only",
        cors_origins=["http://localhost:3000"],
        log_level="WARNING",
        rate_limit_enabled=False,
    )


def test_invite_only_blocks_open_registration_without_creating_user_or_org(
    make_client: Callable[..., TestClient],
    pg_test_url: str,
    db_session: Session,
) -> None:
    client = make_client(custom_settings=_invite_only_settings(pg_test_url))
    uid = uuid.uuid4().hex[:10]
    email = f"uninvited.{uid}@example.invalid"
    org_name = f"Uninvited Firm {uid}"

    resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": email,
            "password": "StrongPractice!2026",
            "fullName": "Uninvited User",
            "organizationName": org_name,
        },
    )

    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "PILOT_INVITE_REQUIRED"
    assert db_session.scalar(select(User).where(func.lower(User.email) == email)) is None
    assert db_session.scalar(select(Organization).where(Organization.name == org_name)) is None


def test_pilot_invite_valid_single_use_and_rejection_states(
    make_client: Callable[..., TestClient],
    pg_test_url: str,
    db_session: Session,
) -> None:
    client = make_client(custom_settings=_invite_only_settings(pg_test_url))
    uid = uuid.uuid4().hex[:10]
    invited_email = f"pilot.{uid}@example.invalid"
    allowed_org = f"Mehta Pilot LLP {uid}"

    invite, raw_token = create_pilot_invitation(
        db_session,
        invited_email=invited_email,
        issued_by="pilot-admin",
        allowed_organization_name=allowed_org,
        expires_hours=24,
    )
    assert invite.token_hash == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert invite.token_hash != raw_token

    # Wrong email rejected cleanly with invite left unused
    wrong_email_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": f"other.{uid}@example.invalid",
            "password": "StrongPractice!2026",
            "fullName": "Wrong Email",
            "organizationName": allowed_org,
            "pilotInviteToken": raw_token,
        },
    )
    assert wrong_email_resp.status_code == 403
    assert wrong_email_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"

    # Missing organization name rejected cleanly for org-restricted invite
    missing_org_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": invited_email,
            "password": "StrongPractice!2026",
            "fullName": "Right Email Missing Org",
            "pilotInviteToken": raw_token,
        },
    )
    assert missing_org_resp.status_code == 403
    assert missing_org_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"
    assert allowed_org not in missing_org_resp.text
    assert raw_token not in missing_org_resp.text
    assert db_session.scalar(select(User).where(func.lower(User.email) == invited_email)) is None

    # Blank organization name rejected cleanly for org-restricted invite
    blank_org_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": invited_email,
            "password": "StrongPractice!2026",
            "fullName": "Right Email Blank Org",
            "organizationName": "   ",
            "pilotInviteToken": raw_token,
        },
    )
    assert blank_org_resp.status_code == 403
    assert blank_org_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"
    assert allowed_org not in blank_org_resp.text
    assert raw_token not in blank_org_resp.text
    assert db_session.scalar(select(User).where(func.lower(User.email) == invited_email)) is None

    # Mismatched organization name rejected cleanly
    wrong_org_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": invited_email,
            "password": "StrongPractice!2026",
            "fullName": "Right Email Wrong Org",
            "organizationName": f"Unauthorized Org {uid}",
            "pilotInviteToken": raw_token,
        },
    )
    assert wrong_org_resp.status_code == 403
    assert wrong_org_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"
    assert allowed_org not in wrong_org_resp.text
    assert raw_token not in wrong_org_resp.text
    assert db_session.scalar(select(User).where(func.lower(User.email) == invited_email)) is None

    # Invite remains unused after all invalid attempts
    db_session.expire_all()
    still_unused = db_session.get(PilotInvitation, invite.id)
    assert still_unused is not None
    assert still_unused.used_at is None
    assert still_unused.used_by_user_id is None

    # Valid registration consumes invite atomically (case-insensitive org match)
    ok_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": invited_email.upper(),
            "password": "StrongPractice!2026",
            "fullName": "CA Pilot Partner",
            "organizationName": f"  {allowed_org.lower()}  ",
            "pilotInviteToken": raw_token,
        },
    )
    assert ok_resp.status_code == 201
    created_user_id = uuid.UUID(ok_resp.json()["user"]["id"])

    db_session.expire_all()
    consumed = db_session.get(PilotInvitation, invite.id)
    assert consumed is not None
    assert consumed.used_at is not None
    assert consumed.used_by_user_id == created_user_id

    # Reusing the same token fails cleanly
    reuse_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": invited_email,
            "password": "StrongPractice!2026",
            "fullName": "Replay Attempt",
            "organizationName": allowed_org,
            "pilotInviteToken": raw_token,
        },
    )
    assert reuse_resp.status_code == 403
    assert reuse_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"


def test_expired_and_revoked_pilot_invites_rejected(
    make_client: Callable[..., TestClient],
    pg_test_url: str,
    db_session: Session,
) -> None:
    client = make_client(custom_settings=_invite_only_settings(pg_test_url))
    uid = uuid.uuid4().hex[:10]

    expired_email = f"expired.{uid}@example.invalid"
    exp_invite, exp_token = create_pilot_invitation(
        db_session,
        invited_email=expired_email,
        issued_by="pilot-admin",
        expires_hours=1,
    )
    exp_invite.expires_at = utc_now() - timedelta(minutes=5)
    db_session.commit()

    exp_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": expired_email,
            "password": "StrongPractice!2026",
            "fullName": "Expired User",
            "pilotInviteToken": exp_token,
        },
    )
    assert exp_resp.status_code == 403
    assert exp_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"

    revoked_email = f"revoked.{uid}@example.invalid"
    rev_invite, rev_token = create_pilot_invitation(
        db_session,
        invited_email=revoked_email,
        issued_by="pilot-admin",
        expires_hours=24,
    )
    assert revoke_pilot_invitations(db_session, invite_id=rev_invite.id) == 1

    rev_resp = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": revoked_email,
            "password": "StrongPractice!2026",
            "fullName": "Revoked User",
            "pilotInviteToken": rev_token,
        },
    )
    assert rev_resp.status_code == 403
    assert rev_resp.json()["error"]["code"] == "INVALID_PILOT_INVITE"


def test_concurrent_pilot_invite_registration_only_succeeds_once(
    make_client: Callable[..., TestClient],
    pg_test_url: str,
    db_session: Session,
) -> None:
    uid = uuid.uuid4().hex[:10]
    race_email = f"race.{uid}@example.invalid"
    _, race_token = create_pilot_invitation(
        db_session,
        invited_email=race_email,
        issued_by="pilot-admin",
        expires_hours=24,
    )
    custom_settings = _invite_only_settings(pg_test_url)

    def _attempt(idx: int) -> int:
        c = make_client(custom_settings=custom_settings)
        res = c.post(
            "/api/v1/auth/register",
            headers={"Origin": "http://localhost:3000"},
            json={
                "email": race_email,
                "password": "StrongPractice!2026",
                "fullName": f"Racer {idx}",
                "organizationName": f"Race Org {uid} {idx}",
                "pilotInviteToken": race_token,
            },
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(list(pool.map(_attempt, [1, 2])))

    assert statuses == [201, 403]
    db_session.expire_all()
    users = list(
        db_session.scalars(select(User).where(func.lower(User.email) == race_email))
    )
    assert len(users) == 1
    workspaces = list(
        db_session.scalars(
            select(Workspace).where(Workspace.name.like(f"Race Org {uid}%"))
        )
    )
    assert len(workspaces) == 1


def test_unrestricted_pilot_invite_allows_omitted_or_custom_organization_name(
    make_client: Callable[..., TestClient],
    pg_test_url: str,
    db_session: Session,
) -> None:
    client = make_client(custom_settings=_invite_only_settings(pg_test_url))
    uid = uuid.uuid4().hex[:10]

    # 1. Unrestricted invite works with organizationName omitted
    no_org_email = f"unrestricted.noorg.{uid}@example.invalid"
    _, no_org_token = create_pilot_invitation(
        db_session,
        invited_email=no_org_email,
        issued_by="pilot-admin",
        allowed_organization_name=None,
        expires_hours=24,
    )
    res_no_org = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": no_org_email,
            "password": "StrongPractice!2026",
            "fullName": "Invited Collaborator",
            "pilotInviteToken": no_org_token,
        },
    )
    assert res_no_org.status_code == 201
    assert res_no_org.json()["organization"] is None

    # 2. Unrestricted invite works with custom organizationName
    with_org_email = f"unrestricted.withorg.{uid}@example.invalid"
    _, with_org_token = create_pilot_invitation(
        db_session,
        invited_email=with_org_email,
        issued_by="pilot-admin",
        allowed_organization_name=None,
        expires_hours=24,
    )
    res_with_org = client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:3000"},
        json={
            "email": with_org_email,
            "password": "StrongPractice!2026",
            "fullName": "Invited Firm Founder",
            "organizationName": f"Custom Pilot Org {uid}",
            "pilotInviteToken": with_org_token,
        },
    )
    assert res_with_org.status_code == 201
    assert res_with_org.json()["organization"]["name"] == f"Custom Pilot Org {uid}"


def test_maintenance_cli_pilot_invite_lifecycle(
    pg_test_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    uid = uuid.uuid4().hex[:10]
    email = f"cli.pilot.{uid}@example.invalid"

    get_settings.cache_clear()
    try:
        monkeypatch.setenv("DATABASE_URL", pg_test_url)
        monkeypatch.setenv("JWT_SECRET_KEY", TEST_JWT_SECRET)
        monkeypatch.setenv("APP_ENV", "test")
        monkeypatch.setenv("COOKIE_SECURE", "false")
        monkeypatch.setenv("LOG_LEVEL", "INFO")

        rc_create = maintenance_main(
            [
                "create-pilot-invite",
                "--email",
                email,
                "--organization-name",
                f"CLI Practice {uid}",
                "--issued-by",
                "ci-operator",
                "--expires-hours",
                "12",
            ]
        )
        assert rc_create == 0
        create_cap = capsys.readouterr()
        created_payload = json.loads(create_cap.out)
        assert created_payload["invitedEmail"] == email
        assert created_payload["token"].startswith("nbw_pilot_")
        assert "Issued pilot invitation" in create_cap.err
        assert created_payload["token"] not in create_cap.err
        assert TEST_JWT_SECRET not in create_cap.out
        assert TEST_JWT_SECRET not in create_cap.err

        rc_list = maintenance_main(["list-pilot-invites"])
        assert rc_list == 0
        list_cap = capsys.readouterr()
        assert created_payload["token"] not in list_cap.out
        assert created_payload["token"] not in list_cap.err
        list_payload = json.loads(list_cap.out)
        assert any(
            item["id"] == created_payload["id"] and item["status"] == "ACTIVE"
            for item in list_payload["items"]
        )

        rc_revoke = maintenance_main(["revoke-pilot-invite", "--id", created_payload["id"]])
        assert rc_revoke == 0
        revoke_cap = capsys.readouterr()
        revoke_payload = json.loads(revoke_cap.out)
        assert revoke_payload["revokedCount"] == 1
        assert "Revoked 1 active pilot invitation" in revoke_cap.err
        assert created_payload["token"] not in revoke_cap.err
    finally:
        get_settings.cache_clear()


def test_maintenance_cli_subprocess_pilot_invite_parses_clean_json_stdout(
    pg_test_url: str,
) -> None:
    uid = uuid.uuid4().hex[:10]
    email = f"cli.subproc.{uid}@example.invalid"
    backend_root = str(Path(__file__).resolve().parents[1])

    env = os.environ.copy()
    env["DATABASE_URL"] = pg_test_url
    env["JWT_SECRET_KEY"] = TEST_JWT_SECRET
    env["APP_ENV"] = "test"
    env["COOKIE_SECURE"] = "false"
    env["LOG_LEVEL"] = "INFO"
    env["PYTHONPATH"] = backend_root

    create_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.maintenance",
            "create-pilot-invite",
            "--email",
            email,
            "--organization-name",
            f"Subproc Practice {uid}",
            "--issued-by",
            "ci-subprocess",
        ],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    created = json.loads(create_proc.stdout)
    assert created["invitedEmail"] == email
    assert created["token"].startswith("nbw_pilot_")
    assert "Issued pilot invitation" in create_proc.stderr
    assert created["token"] not in create_proc.stderr

    revoke_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.maintenance",
            "revoke-pilot-invite",
            "--id",
            created["id"],
        ],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    revoked = json.loads(revoke_proc.stdout)
    assert revoked["revokedCount"] == 1
    assert "Revoked 1 active pilot invitation" in revoke_proc.stderr
