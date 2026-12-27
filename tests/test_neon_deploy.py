import json
from types import SimpleNamespace

from app.db import (
    _PgConnWrapper,
    _PgRow,
    _translate_sql,
    get_conn,
    get_database_url,
    is_postgres,
)


def test_postgres_url_detection_and_normalization(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert is_postgres() is False

    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@ep-cool-pooler.neon.tech/neondb?sslmode=require")
    assert get_database_url().startswith("postgresql://")
    assert is_postgres() is True


def test_translate_sql_preserves_quoted_question_marks():
    sql = "SELECT * FROM users WHERE email = ? AND title = 'Why?' AND updated_at = datetime('now')"
    out = _translate_sql(sql)
    assert out.count("%s") == 1
    assert "'Why?'" in out
    assert "to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')" in out


def test_pg_row_sqlite_compatibility():
    row = _PgRow(["id", "name", "email"], (7, "Rahul", "r@example.com"))
    assert row[0] == 7
    assert row["name"] == "Rahul"
    assert len(row) == 3
    assert list(row) == [7, "Rahul", "r@example.com"]
    assert dict(row) == {"id": 7, "name": "Rahul", "email": "r@example.com"}


def test_pg_conn_wrapper_insert_returning_id():
    recorded = []

    class FakeCursor:
        def __init__(self):
            self.description = [SimpleNamespace(name="id")]
            self.rowcount = 1

        def execute(self, sql, params=None):
            recorded.append((sql, params))

        def fetchone(self):
            return (19,)

    class FakeRawConn:
        def cursor(self):
            return FakeCursor()

    wrapper = _PgConnWrapper(FakeRawConn())
    cur = wrapper.execute("INSERT INTO users (name) VALUES (?)", ("Teacher A",))
    assert cur.lastrowid == 19
    assert recorded[0][0].endswith("RETURNING id")
    assert "%s" in recorded[0][0]

    # app_settings has primary key `key`, not `id` -> must not append RETURNING id
    wrapper.execute("INSERT INTO app_settings (key, value) VALUES (?, ?)", ("k", "v"))
    assert "RETURNING id" not in recorded[1][0]


def test_db_persisted_attachment_survives_ephemeral_disk_wipe(admin_client, isolated_env):
    admin_client.post(
        "/register",
        data={
            "name": "Render Disk Tester",
            "email": "disk@school.edu",
            "mobile": "9845111222",
            "password": "Password123",
            "confirm_password": "Password123",
            "school_name": "GHPS",
            "teacher_code": "KGID-88",
            "district": "Central Zone",
            "subject_grade": "Math",
            "years_experience": "4",
        },
    )
    with get_conn() as conn:
        conn.execute("UPDATE users SET is_verified = 1 WHERE email = 'disk@school.edu'")
        drv_id = conn.execute("SELECT id FROM application_drives LIMIT 1").fetchone()["id"]
        fields = json.loads(
            conn.execute("SELECT form_fields_json FROM application_drives WHERE id = ?", (drv_id,)).fetchone()[0]
        )

    admin_client.get("/admin/logout")
    admin_client.post("/login", data={"identifier": "disk@school.edu", "password": "Password123"})
    payload = {f["name"]: "TestVal" for f in fields}
    res = admin_client.post(
        f"/applications/{drv_id}/apply",
        data=payload,
        files={"attachment": ("certificate.pdf", b"%PDF-1.4\npersistent-bytes", "application/pdf")},
        follow_redirects=False,
    )
    assert res.status_code == 303

    with get_conn() as conn:
        fname = conn.execute("SELECT attachment_filename FROM application_submissions LIMIT 1").fetchone()["attachment_filename"]

    # Simulate Render free-tier ephemeral disk wipe
    disk_file = isolated_env["uploads"] / fname
    if disk_file.exists():
        disk_file.unlink()
    assert not disk_file.exists()

    # Download still succeeds cleanly from DB blob!
    dl = admin_client.get(f"/uploads/{fname}")
    assert dl.status_code == 200
    assert b"persistent-bytes" in dl.content
