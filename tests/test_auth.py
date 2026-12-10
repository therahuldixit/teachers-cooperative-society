import re

from app.db import get_conn


def test_auth_mobile_only_and_email_only_registration_and_login(client):
    # Mobile-only teacher registration
    res_m = client.post(
        "/register",
        data={
            "name": "Mobile Only Teacher",
            "email": "",
            "mobile": "+91 98451-00001",
            "password": "MobilePass1",
            "confirm_password": "MobilePass1",
            "school_name": "GPS West",
            "teacher_code": "KGID-1001",
            "district": "North Zone",
            "subject_grade": "English",
            "years_experience": "4",
        },
        follow_redirects=False,
    )
    assert res_m.status_code == 303 and "/portal" in res_m.headers["location"]
    client.get("/logout")

    # Login with 0-prefixed mobile fails with wrong password, succeeds with right password
    bad = client.post("/login", data={"identifier": "09845100001", "password": "WrongPassword"}, follow_redirects=False)
    assert bad.status_code == 303 and "err=" in bad.headers["location"]

    ok = client.post("/login", data={"identifier": "09845100001", "password": "MobilePass1"}, follow_redirects=False)
    assert ok.status_code == 303 and ok.headers["location"] == "/portal"
    client.get("/logout")

    # Duplicate mobile blocked
    dup = client.post(
        "/register",
        data={
            "name": "Dup Mobile",
            "email": "",
            "mobile": "9845100001",
            "password": "Password1",
            "confirm_password": "Password1",
            "school_name": "GPS",
            "teacher_code": "K2",
            "district": "North Zone",
            "subject_grade": "Art",
            "years_experience": "2",
        },
        follow_redirects=False,
    )
    assert dup.status_code == 303 and "mobile+number+already+exists" in dup.headers["location"]


def test_auth_forgot_and_reset_password_single_use_flow(client, isolated_env):
    client.post(
        "/register",
        data={
            "name": "Reset Flow Teacher",
            "email": "reset.flow@gmail.com",
            "mobile": "9845222333",
            "password": "OldPassword1",
            "confirm_password": "OldPassword1",
            "school_name": "GHPS",
            "teacher_code": "KGID-2233",
            "district": "Central Zone",
            "subject_grade": "Hindi",
            "years_experience": "7",
        },
    )
    client.get("/logout")

    # Request reset by mobile number (account has email on file -> delivers token)
    fp = client.post("/forgot-password", data={"identifier": "9845222333"}, follow_redirects=False)
    assert fp.status_code == 303 and "msg=" in fp.headers["location"]

    outbox = isolated_env["outbox"].read_text(encoding="utf-8")
    m = re.search(r"/reset-password\?token=([A-Za-z0-9_-]+)", outbox)
    assert m is not None
    token = m.group(1)

    # Reset page valid
    assert client.get(f"/reset-password?token={token}").status_code == 200

    # Complete reset
    rp = client.post(
        "/reset-password",
        data={"token": token, "password": "BrandNewPassword9", "confirm_password": "BrandNewPassword9"},
        follow_redirects=False,
    )
    assert rp.status_code == 303 and "/login?msg=" in rp.headers["location"]

    # Old password rejected, new password accepted
    old_login = client.post("/login", data={"identifier": "reset.flow@gmail.com", "password": "OldPassword1"}, follow_redirects=False)
    assert "err=" in old_login.headers["location"]
    new_login = client.post("/login", data={"identifier": "reset.flow@gmail.com", "password": "BrandNewPassword9"}, follow_redirects=False)
    assert new_login.headers["location"] == "/portal"

    # Reusing same token fails
    reuse = client.post(
        "/reset-password",
        data={"token": token, "password": "AnotherPassword1", "confirm_password": "AnotherPassword1"},
        follow_redirects=False,
    )
    assert "/forgot-password?err=" in reuse.headers["location"]


def test_auth_role_isolation_teacher_blocked_from_admin(admin_client):
    admin_client.post(
        "/register",
        data={
            "name": "Regular Teacher",
            "email": "reg@school.edu",
            "mobile": "9845444555",
            "password": "TeacherPass9",
            "confirm_password": "TeacherPass9",
            "school_name": "GPS",
            "teacher_code": "T-10",
            "district": "South Zone",
            "subject_grade": "Math",
            "years_experience": "3",
        },
    )
    admin_client.get("/admin/logout")

    # Teacher tries signing into /admin/login -> rejected
    adm_try = admin_client.post("/admin/login", data={"identifier": "reg@school.edu", "password": "TeacherPass9"}, follow_redirects=False)
    assert adm_try.status_code == 303 and "restricted" in adm_try.headers["location"].lower()

    # Teacher signs into /login, then probes all /admin* routes
    admin_client.post("/login", data={"identifier": "reg@school.edu", "password": "TeacherPass9"})
    for get_route in ["/admin/dashboard", "/admin/applications", "/admin/submissions", "/admin/announcements", "/admin/teachers", "/admin/inquiries", "/admin/smtp", "/admin/account"]:
        r = admin_client.get(get_route, follow_redirects=False)
        assert r.status_code == 303 and "/admin/login" in r.headers["location"]

    for post_route in ["/admin/applications/create", "/admin/announcements/create", "/admin/smtp/save", "/admin/account/purge-samples"]:
        r = admin_client.post(post_route, data={"title": "x"}, follow_redirects=False)
        assert r.status_code == 403

    # Unverified teacher blocked from submitting application
    with get_conn() as conn:
        drv_id = conn.execute("SELECT id FROM application_drives LIMIT 1").fetchone()["id"]
    apply_try = admin_client.post(f"/applications/{drv_id}/apply", data={}, follow_redirects=False)
    assert apply_try.status_code == 303 and "verification" in apply_try.headers["location"].lower()
