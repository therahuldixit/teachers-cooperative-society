from app.db import get_conn
from app.i18n import STANDARD_FIELDS_TEXT


def test_whitebox_no_plaintext_passwords_or_tokens_in_db(admin_client):
    admin_client.post(
        "/register",
        data={
            "name": "WhiteBox Teacher",
            "email": "wb.teacher@school.edu",
            "mobile": "9845123123",
            "password": "PlainTextPassword99",
            "confirm_password": "PlainTextPassword99",
            "school_name": "GHPS Tumakuru",
            "teacher_code": "KGID-7711",
            "district": "Central Zone",
            "subject_grade": "Science",
            "years_experience": "6",
        },
    )
    admin_client.post("/forgot-password", data={"identifier": "wb.teacher@school.edu"})

    with get_conn() as conn:
        user_row = conn.execute(
            "SELECT password_hash FROM users WHERE email = 'wb.teacher@school.edu'"
        ).fetchone()
        assert user_row is not None
        assert "PlainTextPassword99" not in user_row["password_hash"]
        assert "$" in user_row["password_hash"]

        reset_row = conn.execute("SELECT token_hash, used FROM password_resets ORDER BY id DESC LIMIT 1").fetchone()
        assert reset_row is not None
        assert len(reset_row["token_hash"]) == 64  # SHA-256 hex digest
        assert reset_row["used"] == 0


def test_whitebox_minimum_10_fields_validation_branch(admin_client):
    resp = admin_client.post(
        "/admin/applications/create",
        data={
            "title": "Too Few Fields",
            "category": "Loan Applications",
            "summary": "Short",
            "eligibility": "Teachers",
            "deadline": "2027-01-01",
            "field_labels": "Field One | Enter 1\nField Two | Enter 2",
        },
        follow_redirects=False,
    )
    assert resp.status_code == 303
    assert "Minimum+10" in resp.headers["location"]

    with get_conn() as conn:
        assert conn.execute("SELECT id FROM application_drives WHERE title = 'Too Few Fields'").fetchone() is None


def test_whitebox_deleting_admin_nullifies_drive_foreign_key(admin_client):
    # Create secondary admin
    admin_client.post(
        "/admin/account/add-handler",
        data={
            "name": "Secondary Admin",
            "email": "sec.adm@society.org",
            "mobile": "",
            "subject_grade": "Secretary",
            "password": "SecPassword1!",
        },
    )
    with get_conn() as conn:
        sec_id = conn.execute("SELECT id FROM users WHERE email = 'sec.adm@society.org'").fetchone()["id"]
        # Assign existing initial drive's created_by to secondary admin to simulate real FK link
        conn.execute("UPDATE application_drives SET created_by = ?", (sec_id,))

    resp = admin_client.post(f"/admin/account/delete-handler/{sec_id}", follow_redirects=False)
    assert resp.status_code == 303
    assert "removed" in resp.headers["location"].lower()

    with get_conn() as conn:
        assert conn.execute("SELECT id FROM users WHERE id = ?", (sec_id,)).fetchone() is None
        drv = conn.execute("SELECT created_by FROM application_drives LIMIT 1").fetchone()
        assert drv["created_by"] is None


def test_whitebox_duplicate_submission_and_file_upload_branches(admin_client):
    # Register & verify teacher
    t_reg = admin_client.post(
        "/register",
        data={
            "name": "Upload Tester",
            "email": "up.test@school.edu",
            "mobile": "9845667788",
            "password": "TeacherPass1!",
            "confirm_password": "TeacherPass1!",
            "school_name": "GHS Chikkanayakanahalli",
            "teacher_code": "KGID-5544",
            "district": "Central Zone",
            "subject_grade": "Kannada",
            "years_experience": "9",
        },
        follow_redirects=False,
    )
    assert t_reg.status_code == 303
    with get_conn() as conn:
        tid = conn.execute("SELECT id FROM users WHERE email = 'up.test@school.edu'").fetchone()["id"]
        drv_id = conn.execute("SELECT id FROM application_drives WHERE status = 'open' LIMIT 1").fetchone()["id"]
        conn.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (tid,))

    # Sign in as teacher
    admin_client.get("/admin/logout")
    admin_client.post("/login", data={"identifier": "up.test@school.edu", "password": "TeacherPass1!"})

    with get_conn() as conn:
        import json
        fields = json.loads(conn.execute("SELECT form_fields_json FROM application_drives WHERE id = ?", (drv_id,)).fetchone()[0])

    valid_payload = {f["name"]: f"Sample {f['name']}" for f in fields}

    # Disallowed attachment extension (.exe) must be rejected
    bad_file_res = admin_client.post(
        f"/applications/{drv_id}/apply",
        data=valid_payload,
        files={"attachment": ("malware.exe", b"MZ...", "application/octet-stream")},
        follow_redirects=False,
    )
    assert bad_file_res.status_code == 303
    assert "PDF" in bad_file_res.headers["location"]

    # Valid submission with PDF succeeds
    ok_res = admin_client.post(
        f"/applications/{drv_id}/apply",
        data=valid_payload,
        files={"attachment": ("proof.pdf", b"%PDF-1.4\n%", "application/pdf")},
        follow_redirects=False,
    )
    assert ok_res.status_code == 303
    assert "/portal" in ok_res.headers["location"]

    # Second submission for same drive rejected
    dup_res = admin_client.post(f"/applications/{drv_id}/apply", data=valid_payload, follow_redirects=False)
    assert dup_res.status_code == 303
    assert "already+submitted" in dup_res.headers["location"]
