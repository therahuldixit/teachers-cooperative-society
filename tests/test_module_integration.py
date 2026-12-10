import json
import re

from app.db import get_conn
from app.i18n import STANDARD_FIELDS_TEXT
from app.mailer import get_smtp_config, is_smtp_configured, send_email
from app.realtime import format_sse, publish_event, subscribe, unsubscribe


def test_module_mailer_outbox_and_whitespace_stripping(isolated_env, admin_client):
    assert is_smtp_configured() is False

    admin_client.post(
        "/admin/smtp/save",
        data={
            "smtp_host": "smtp.gmail.com",
            "smtp_port": "587",
            "smtp_user": "society@gmail.com",
            "smtp_pass": "abcd efgh ijkl mnop",
            "smtp_from": "Society <society@gmail.com>",
            "public_base_url": "http://192.168.1.50:8000/",
        },
    )
    cfg = get_smtp_config()
    assert cfg["smtp_pass"] == "abcdefghijklmnop"
    assert is_smtp_configured(cfg) is True

    # Reset SMTP to empty to verify local outbox fallback module behavior
    with get_conn() as conn:
        conn.execute("DELETE FROM app_settings WHERE key LIKE 'smtp_%'")
    sent, detail = send_email("user@example.com", "Test Outbox", "Reset link body")
    assert sent is False
    assert "email_outbox.log" in detail
    assert "Test Outbox" in isolated_env["outbox"].read_text(encoding="utf-8")


def test_module_realtime_event_bus_and_sse_formatting(isolated_env):
    q = subscribe()
    try:
        ev = publish_event("drive_created", "New Scheme", "Details", target_role="all")
        assert ev["title"] == "New Scheme"
        queued = q.get_nowait()
        assert queued["id"] == ev["id"]
        sse_text = format_sse("society_event", queued)
        assert sse_text.startswith("event: society_event\ndata: ")
        assert sse_text.endswith("\n\n")
    finally:
        unsubscribe(q)

    with get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM activity_log WHERE title = 'New Scheme'").fetchone()[0]
        assert cnt == 1


def test_integration_full_society_lifecycle(client):
    # 1. Admin setup
    setup = client.post(
        "/admin/setup",
        data={
            "name": "Society President",
            "email": "president@society.org",
            "mobile": "9845000011",
            "teacher_code": "SOC-01",
            "password": "AdminPassword1",
            "confirm_password": "AdminPassword1",
        },
        follow_redirects=False,
    )
    assert setup.status_code == 303

    # 2. Admin releases a custom Loan application
    create_res = client.post(
        "/admin/applications/create",
        data={
            "title": "Integration Housing Loan",
            "category": "Loan Applications",
            "summary": "Low interest housing loan for teachers.",
            "eligibility": "3+ years teaching service",
            "deadline": "2027-06-30",
            "is_featured": "1",
            "field_labels": STANDARD_FIELDS_TEXT,
        },
        follow_redirects=False,
    )
    assert create_res.status_code == 303

    with get_conn() as conn:
        drv = conn.execute("SELECT id, form_fields_json FROM application_drives WHERE title = 'Integration Housing Loan'").fetchone()
        assert drv is not None
        drv_id = drv["id"]
        fields = json.loads(drv["form_fields_json"])

    # 3. Admin publishes an announcement
    ann_res = client.post(
        "/admin/announcements/create",
        data={
            "title": "Integration Circular",
            "category": "urgent",
            "summary": "Apply online soon.",
            "content": "Full integration notice body.",
            "is_pinned": "1",
        },
        follow_redirects=False,
    )
    assert ann_res.status_code == 303

    # 4. Log out Admin, Register a new Teacher using Mobile + Email
    client.get("/admin/logout")
    reg_res = client.post(
        "/register",
        data={
            "name": "Sita Devi",
            "email": "sita.devi@school.org",
            "mobile": "9845334455",
            "password": "SitaPassword1",
            "confirm_password": "SitaPassword1",
            "school_name": "GHPS Tumakuru",
            "teacher_code": "KGID-3322",
            "district": "South Zone",
            "subject_grade": "Social Science",
            "years_experience": "12",
        },
        follow_redirects=False,
    )
    assert reg_res.status_code == 303

    # 5. Visitor submits contact inquiry -> Admin verifies teacher & approves submission -> resolves inquiry
    client.post(
        "/contact",
        data={
            "name": "Visitor Inquiry",
            "email": "visitor@school.org",
            "school_name": "GPS East",
            "subject": "Membership query",
            "message": "How quickly are applications reviewed?",
        },
    )

    # Admin verifies teacher
    client.get("/logout")
    client.post("/admin/login", data={"identifier": "9845000011", "password": "AdminPassword1"})
    with get_conn() as conn:
        tid = conn.execute("SELECT id FROM users WHERE email = 'sita.devi@school.org'").fetchone()["id"]
        inq_id = conn.execute("SELECT id FROM inquiries WHERE email = 'visitor@school.org'").fetchone()["id"]
    client.post(f"/admin/teachers/{tid}/verify")
    client.post(f"/admin/inquiries/{inq_id}/toggle")

    # 6. Teacher signs in and submits application
    client.get("/admin/logout")
    client.post("/login", data={"identifier": "9845334455", "password": "SitaPassword1"})
    payload = {f["name"]: f"Value for {f['name']}" for f in fields}
    apply_res = client.post(f"/applications/{drv_id}/apply", data=payload, follow_redirects=False)
    assert apply_res.status_code == 303 and "/portal" in apply_res.headers["location"]

    # 7. Admin approves submission and exports CSV
    client.get("/logout")
    client.post("/admin/login", data={"identifier": "president@society.org", "password": "AdminPassword1"})
    with get_conn() as conn:
        sub = conn.execute("SELECT id, reference_code FROM application_submissions WHERE teacher_id = ?", (tid,)).fetchone()
    client.post(
        f"/admin/submissions/{sub['id']}/review",
        data={"status": "approved", "handler_notes": "Sanctioned in committee meeting."},
    )
    csv_res = client.get("/admin/submissions/export")
    assert csv_res.status_code == 200
    assert sub["reference_code"] in csv_res.text
    assert "Sita Devi" in csv_res.text

    # 8. Teacher sees APPROVED and handler remarks live on /portal
    client.get("/admin/logout")
    client.post("/login", data={"identifier": "sita.devi@school.org", "password": "SitaPassword1"})
    portal_html = client.get("/portal").text
    assert sub["reference_code"] in portal_html
    assert "APPROVED" in portal_html
    assert "Sanctioned in committee meeting." in portal_html
