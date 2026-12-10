import gc
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import app.auth as auth_mod
import app.db as db_mod
import app.mailer as mailer_mod
import app.main as main_mod
from app.db import init_db, seed_db


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch):
    """Isolate SQLite DB, uploads, session secret, and email outbox log from production data."""
    test_db = tmp_path / "test_society.db"
    test_uploads = tmp_path / "uploads"
    test_uploads.mkdir(parents=True, exist_ok=True)
    test_outbox = tmp_path / "email_outbox.log"
    test_secret = tmp_path / ".session_secret"

    monkeypatch.setattr(db_mod, "DB_PATH", test_db)
    monkeypatch.setattr(main_mod, "UPLOAD_DIR", test_uploads)
    monkeypatch.setattr(mailer_mod, "OUTBOX_LOG", test_outbox)
    monkeypatch.setattr(auth_mod, "SECRET_FILE", test_secret)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_PORT", raising=False)
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASS", raising=False)
    monkeypatch.delenv("SMTP_FROM", raising=False)
    monkeypatch.delenv("APP_BASE_URL", raising=False)

    init_db()
    seed_db(auth_mod.hash_password)
    yield {
        "db_path": test_db,
        "uploads": test_uploads,
        "outbox": test_outbox,
        "secret_file": test_secret,
    }
    gc.collect()


@pytest.fixture()
def client(isolated_env):
    with TestClient(main_mod.app) as c:
        yield c


@pytest.fixture()
def admin_client(client):
    res = client.post(
        "/admin/setup",
        data={
            "name": "Chief Test Admin",
            "email": "admin@society.org",
            "mobile": "9845000099",
            "teacher_code": "SOC-ADM-1",
            "password": "AdminPass99!",
            "confirm_password": "AdminPass99!",
        },
        follow_redirects=False,
    )
    assert res.status_code == 303
    return client
