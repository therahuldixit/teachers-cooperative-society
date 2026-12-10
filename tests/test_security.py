from app.db import get_conn


def test_security_xss_escaping_in_templates(admin_client):
    xss_payload = "<script>alert('XSS')</script>"
    admin_client.post(
        "/contact",
        data={
            "name": xss_payload,
            "email": "xss@school.edu",
            "school_name": xss_payload,
            "subject": xss_payload,
            "message": xss_payload,
        },
    )
    inq_html = admin_client.get("/admin/inquiries").text
    assert xss_payload not in inq_html
    assert "&lt;script&gt;alert(&#39;XSS&#39;)&lt;/script&gt;" in inq_html or "&lt;script&gt;" in inq_html


def test_security_open_redirect_prevention(client):
    # /set-lang must reject protocol-relative or external URLs
    r1 = client.get("/set-lang/kn?next=//evil.com", follow_redirects=False)
    assert r1.headers["location"] == "/"
    r2 = client.get("/set-lang/en?next=https://evil.com", follow_redirects=False)
    assert r2.headers["location"] == "/"

    # /login next_url must reject protocol-relative (//evil.com) or external URLs
    client.post(
        "/register",
        data={
            "name": "Redirect Tester",
            "email": "redir@school.edu",
            "mobile": "",
            "password": "Password123",
            "confirm_password": "Password123",
            "school_name": "School",
            "teacher_code": "T99",
            "district": "Central Zone",
            "subject_grade": "CS",
            "years_experience": "3",
        },
    )
    client.get("/logout")
    login_evil = client.post(
        "/login",
        data={"identifier": "redir@school.edu", "password": "Password123", "next_url": "//evil.com/phish"},
        follow_redirects=False,
    )
    assert login_evil.status_code == 303
    assert login_evil.headers["location"] == "/portal"


def test_security_sql_injection_resilience(client, admin_client):
    sqli = "' OR '1'='1"
    r = client.post("/login", data={"identifier": sqli, "password": sqli}, follow_redirects=False)
    assert r.status_code == 303 and "err=" in r.headers["location"]

    # Parameterized search filter in admin endpoints
    assert admin_client.get(f"/admin/teachers?q={sqli}").status_code == 200
    assert admin_client.get(f"/admin/submissions?q={sqli}").status_code == 200
    assert admin_client.get(f"/announcements?q={sqli}").status_code == 200


def test_security_upload_access_control_and_idor(admin_client):
    # Register two verified teachers
    for idx, email in ((1, "t1@school.edu"), (2, "t2@school.edu")):
        admin_client.post(
            "/register",
            data={
                "name": f"Teacher {idx}",
                "email": email,
                "mobile": "",
                "password": "Password123",
                "confirm_password": "Password123",
                "school_name": "GHS",
                "teacher_code": f"KGID-{idx}",
                "district": "Central Zone",
                "subject_grade": "Math",
                "years_experience": "5",
            },
        )
    with get_conn() as conn:
        conn.execute("UPDATE users SET is_verified = 1 WHERE role = 'teacher'")
        drv_id = conn.execute("SELECT id FROM application_drives LIMIT 1").fetchone()["id"]
        import json
        fields = json.loads(conn.execute("SELECT form_fields_json FROM application_drives WHERE id = ?", (drv_id,)).fetchone()[0])

    # Teacher 1 uploads a private attachment
    admin_client.get("/admin/logout")
    admin_client.post("/login", data={"identifier": "t1@school.edu", "password": "Password123"})
    payload = {f["name"]: "Val" for f in fields}
    admin_client.post(
        f"/applications/{drv_id}/apply",
        data=payload,
        files={"attachment": ("private_t1.pdf", b"%PDF-1.4\n%", "application/pdf")},
    )
    with get_conn() as conn:
        fname = conn.execute("SELECT attachment_filename FROM application_submissions LIMIT 1").fetchone()["attachment_filename"]
    assert admin_client.get(f"/uploads/{fname}").status_code == 200

    # Teacher 2 cannot download Teacher 1's attachment (IDOR)
    admin_client.get("/logout")
    admin_client.post("/login", data={"identifier": "t2@school.edu", "password": "Password123"})
    assert admin_client.get(f"/uploads/{fname}").status_code == 403

    # Unauthenticated request denied; path traversal denied
    admin_client.get("/logout")
    assert admin_client.get(f"/uploads/{fname}").status_code == 401
    assert admin_client.get("/uploads/../../data/society.db").status_code in (401, 404)


def test_security_cookie_flags_and_no_demo_leaks(client):
    res = client.post(
        "/admin/setup",
        data={
            "name": "Sec Admin",
            "email": "sec@society.org",
            "mobile": "9845999000",
            "teacher_code": "ADM-SEC",
            "password": "StrongAdminPass1!",
            "confirm_password": "StrongAdminPass1!",
        },
        follow_redirects=False,
    )
    set_cookie = res.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    # Confirm no demo credentials appear on login pages and no PII leaks in /api/live-snapshot
    for url in ("/login", "/admin/login"):
        html = client.get(url).text
        for bad in ("Demo Credentials", "Quick Test Accounts", "Teacher@2026", "Handler@2026"):
            assert bad not in html

    snap_text = client.get("/api/live-snapshot").text
    assert "sec@society.org" not in snap_text
    assert "9845999000" not in snap_text
