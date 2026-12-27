import json
import smtplib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app.db as db_mod
import app.main as main_mod
from app.db import (
    DatabasePoolExhaustedError,
    export_backup_payload,
    get_conn,
    init_db,
    reset_pool,
    restore_backup_payload,
    seed_db,
)
from app.i18n import STANDARD_FIELDS_TEXT
from app.mailer import send_email, send_submission_receipt_email


def test_db_pool_exhaustion_and_http_503(client, monkeypatch):
    monkeypatch.setenv("DB_POOL_MAX", "2")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "0.08")
    reset_pool()

    with get_conn(), get_conn():
        with pytest.raises(DatabasePoolExhaustedError):
            with get_conn():
                pass

        resp = client.get("/api/live-snapshot")
        assert resp.status_code == 503
        assert "exhausted" in resp.json()["detail"].lower()

    reset_pool()


def test_db_concurrent_requests_handling(client):
    def hit_endpoints(i: int):
        r1 = client.get("/api/live-snapshot")
        r2 = client.post(
            "/contact",
            data={
                "name": f"Concurrent Teacher {i}",
                "email": f"conc{i}@school.edu",
                "school_name": "GHPS",
                "subject": f"Query {i}",
                "message": "Concurrent write check",
            },
            follow_redirects=False,
        )
        return r1.status_code, r2.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(hit_endpoints, range(16)))

    for snap_code, post_code in results:
        assert snap_code == 200
        assert post_code == 303

    with get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM inquiries").fetchone()[0]
    assert cnt == 16


def test_db_failed_transaction_rolls_back_atomically(isolated_env):
    with pytest.raises(RuntimeError, match="boom"):
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO inquiries (name, email, subject, message) VALUES (?, ?, ?, ?)",
                ("Should Rollback", "rb@school.edu", "Subj", "Msg"),
            )
            raise RuntimeError("boom")

    with get_conn() as conn:
        row = conn.execute("SELECT id FROM inquiries WHERE email = 'rb@school.edu'").fetchone()
    assert row is None


def test_backup_security_rejects_unauthorized_and_csrf(admin_client):
    # Extract session-bound csrf_token rendered in /admin/account
    acc_html = admin_client.get("/admin/account").text
    assert "/admin/backup.json?csrf_token=" in acc_html
    token = acc_html.split("/admin/backup.json?csrf_token=", 1)[1].split('"', 1)[0]
    from urllib.parse import unquote

    csrf_tok = unquote(token)

    # 1. Missing CSRF token -> 403
    assert admin_client.get("/admin/backup.json").status_code == 403

    # 2. Forged/wrong CSRF token -> 403
    assert admin_client.get("/admin/backup.json?csrf_token=forged.9999999999.bad").status_code == 403

    # 3. Cross-site Sec-Fetch-Site or Origin -> 403 even with valid CSRF token
    cross_site = admin_client.get(
        f"/admin/backup.json?csrf_token={token}",
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert cross_site.status_code == 403

    evil_origin = admin_client.get(
        f"/admin/backup.json?csrf_token={token}",
        headers={"Origin": "https://evil.example.com"},
    )
    assert evil_origin.status_code == 403

    # 4. Valid same-origin admin request with CSRF token -> 200 JSON + no-store
    ok = admin_client.get(f"/admin/backup.json?csrf_token={token}")
    assert ok.status_code == 200
    assert ok.headers.get("cache-control") == "no-store"
    assert ok.json()["format_version"] == 1

    # 5. Restore without CSRF token -> 403
    bad_restore = admin_client.post(
        "/admin/backup/restore",
        files={"backup_file": ("backup.json", ok.content, "application/json")},
    )
    assert bad_restore.status_code == 403

    # 6. Teacher account blocked from /admin/backup.json -> 403
    admin_client.post(
        "/register",
        data={
            "name": "Backup Probe Teacher",
            "email": "probe@school.edu",
            "mobile": "9845777888",
            "password": "Password123",
            "confirm_password": "Password123",
            "school_name": "GPS",
            "teacher_code": "T-1",
            "district": "Central Zone",
            "subject_grade": "Math",
            "years_experience": "2",
        },
    )
    admin_client.get("/admin/logout")
    admin_client.post("/login", data={"identifier": "probe@school.edu", "password": "Password123"})
    assert admin_client.get(f"/admin/backup.json?csrf_token={csrf_tok}").status_code == 403

    # 7. Unauthenticated user blocked -> 403
    admin_client.get("/logout")
    assert admin_client.get("/admin/backup.json").status_code == 403


def test_backup_json_export_and_restore_into_fresh_test_db(admin_client, tmp_path: Path, monkeypatch):
    # Populate custom drive, announcement, verified teacher, submission with PDF attachment, inquiry
    admin_client.post(
        "/admin/applications/create",
        data={
            "title": "Backup Loan Drive",
            "category": "Loan Applications",
            "summary": "Backup test",
            "eligibility": "Teachers",
            "deadline": "2027-03-01",
            "field_labels": STANDARD_FIELDS_TEXT,
        },
    )
    admin_client.post(
        "/admin/announcements/create",
        data={
            "title": "Backup Announcement",
            "category": "circular",
            "summary": "Summary",
            "content": "Body",
        },
    )
    admin_client.post(
        "/register",
        data={
            "name": "Backup Teacher",
            "email": "backup.teacher@school.edu",
            "mobile": "9845112200",
            "password": "BackupPass1",
            "confirm_password": "BackupPass1",
            "school_name": "GHPS",
            "teacher_code": "KGID-B1",
            "district": "Central Zone",
            "subject_grade": "Math",
            "years_experience": "5",
        },
    )
    with get_conn() as conn:
        conn.execute("UPDATE users SET is_verified = 1 WHERE email = 'backup.teacher@school.edu'")
        drv_row = conn.execute(
            "SELECT id, form_fields_json FROM application_drives WHERE title = 'Backup Loan Drive'"
        ).fetchone()
        fields = json.loads(drv_row["form_fields_json"])

    admin_client.get("/admin/logout")
    admin_client.post("/login", data={"identifier": "backup.teacher@school.edu", "password": "BackupPass1"})
    payload = {f["name"]: "Filled" for f in fields}
    admin_client.post(
        f"/applications/{drv_row['id']}/apply",
        data=payload,
        files={"attachment": ("doc.pdf", b"%PDF-1.4\nbackup-binary-proof", "application/pdf")},
    )

    # Sign back in as Admin and download /admin/backup.json via CSRF token
    admin_client.get("/logout")
    admin_client.post("/admin/login", data={"identifier": "admin@society.org", "password": "AdminPass99!"})
    acc_html = admin_client.get("/admin/account").text
    csrf_q = acc_html.split("/admin/backup.json?csrf_token=", 1)[1].split('"', 1)[0]
    backup_resp = admin_client.get(f"/admin/backup.json?csrf_token={csrf_q}")
    assert backup_resp.status_code == 200
    backup_json = backup_resp.json()

    # Point to a brand-new empty SQLite test DB and restore backup
    restored_db = tmp_path / "restored_society.db"
    monkeypatch.setattr(db_mod, "DB_PATH", restored_db)
    reset_pool()
    init_db()
    counts = restore_backup_payload(backup_json)
    assert counts["users"] >= 2
    assert counts["application_submissions"] == 1

    # Re-verify restored DB serves exact teacher, drive, announcement, and binary attachment
    with TestClient(main_mod.app) as restored_client:
        restored_client.post("/login", data={"identifier": "backup.teacher@school.edu", "password": "BackupPass1"})
        portal_html = restored_client.get("/portal").text
        assert "Backup Loan Drive" in portal_html

        with get_conn() as conn:
            fname = conn.execute("SELECT attachment_filename FROM application_submissions LIMIT 1").fetchone()[0]
        dl = restored_client.get(f"/uploads/{fname}")
        assert dl.status_code == 200
        assert b"backup-binary-proof" in dl.content

    # Failed corrupt restore rolls back atomically without corrupting existing DB
    bad_payload = dict(export_backup_payload())
    bad_tables = dict(bad_payload["tables"])
    bad_tables["users"] = [{"id": 1}]  # Missing required 'name' -> KeyError mid-restore
    bad_payload["tables"] = bad_tables
    with pytest.raises(KeyError):
        restore_backup_payload(bad_payload)
    with get_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM application_submissions").fetchone()[0] == 1


def test_external_mailer_retries_backoff_timeout_and_dedup(isolated_env, monkeypatch):
    with get_conn() as conn:
        for k, v in (
            ("smtp_host", "smtp.gmail.com"),
            ("smtp_port", "587"),
            ("smtp_user", "society@gmail.com"),
            ("smtp_pass", "abcd1234efgh5678"),
        ):
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )

    sleeps: list[float] = []
    monkeypatch.setattr("app.mailer.time.sleep", lambda sec: sleeps.append(sec))

    attempts = {"n": 0, "timeouts": []}

    def flaky_deliver(cfg, msg, timeout):
        attempts["n"] += 1
        attempts["timeouts"].append(timeout)
        if attempts["n"] < 3:
            raise TimeoutError("transient SMTP timeout")

    with patch("app.mailer._deliver_once", side_effect=flaky_deliver):
        sent, detail = send_email(
            "teacher@school.edu",
            "Test Retry",
            "Hello",
            idempotency_key="retry-key-1",
            max_retries=3,
            base_backoff=0.25,
            timeout=4.5,
        )
        assert sent is True
        assert detail == "Sent via SMTP."
        assert attempts["n"] == 3
        assert attempts["timeouts"] == [4.5, 4.5, 4.5]
        assert sleeps == [0.25, 0.5]  # Exponential backoff verified

        # Duplicate-delivery protection: calling again with same idempotency_key skips SMTP
        sent2, detail2 = send_email(
            "teacher@school.edu",
            "Test Retry",
            "Hello",
            idempotency_key="retry-key-1",
        )
        assert sent2 is True
        assert "Duplicate delivery prevented" in detail2
        assert attempts["n"] == 3

        # Deterministic submission receipt deduplication
        s1, _ = send_submission_receipt_email("teacher@school.edu", "A", "Loan", "TCS-DEDUP-1")
        s2, d2 = send_submission_receipt_email("teacher@school.edu", "A", "Loan", "TCS-DEDUP-1")
        assert s1 is True and s2 is True
        assert "Duplicate" in d2
        assert attempts["n"] == 4

    # Permanent auth failure must NOT retry multiple times
    auth_attempts = {"n": 0}

    def auth_fail(cfg, msg, timeout):
        auth_attempts["n"] += 1
        raise smtplib.SMTPAuthenticationError(535, b"Bad credentials")

    with patch("app.mailer._deliver_once", side_effect=auth_fail):
        with pytest.raises(smtplib.SMTPAuthenticationError):
            send_email("x@y.com", "Auth", "Body", max_retries=3, base_backoff=0.1)
    assert auth_attempts["n"] == 1


def test_ci_workflow_path_and_deployment_gate():
    wf_path = db_mod.BASE_DIR / ".github" / "workflows" / "ci.yml"
    assert wf_path.exists(), "Workflow must live at .github/workflows/ci.yml"
    text = wf_path.read_text(encoding="utf-8")
    assert "ruff check ." in text
    assert "pytest" in text
    assert "needs: ci" in text

    render_text = (db_mod.BASE_DIR / "render.yaml").read_text(encoding="utf-8")
    assert "autoDeploy: false" in render_text
    seed_db()
