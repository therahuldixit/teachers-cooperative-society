from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.i18n import STANDARD_APPLICANT_FIELDS

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "society.db"


class DatabasePoolExhaustedError(RuntimeError):
    """Raised when no database connection becomes available before pool timeout."""


_POOL_LOCK = threading.Lock()
_PG_POOL: Any = None
_PG_POOL_KEY: tuple[str, int, float] | None = None
_SQLITE_GATE: threading.Semaphore | None = None
_SQLITE_GATE_MAX: int | None = None


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres() -> bool:
    return get_database_url().lower().startswith("postgresql://")


def _pool_limits() -> tuple[int, float]:
    max_conns = max(1, int(os.environ.get("DB_POOL_MAX", "12")))
    timeout_s = max(0.01, float(os.environ.get("DB_POOL_TIMEOUT", "5.0")))
    return max_conns, timeout_s


def reset_pool() -> None:
    """Close and reset cached connection pools/semaphores (useful on shutdown or config change)."""
    global _PG_POOL, _PG_POOL_KEY, _SQLITE_GATE, _SQLITE_GATE_MAX
    with _POOL_LOCK:
        if _PG_POOL is not None:
            try:
                _PG_POOL.close()
            except OSError:
                pass
        _PG_POOL = None
        _PG_POOL_KEY = None
        _SQLITE_GATE = None
        _SQLITE_GATE_MAX = None


def _get_sqlite_gate() -> tuple[threading.Semaphore, float]:
    global _SQLITE_GATE, _SQLITE_GATE_MAX
    max_conns, timeout_s = _pool_limits()
    with _POOL_LOCK:
        if _SQLITE_GATE is None or _SQLITE_GATE_MAX != max_conns:
            _SQLITE_GATE = threading.Semaphore(max_conns)
            _SQLITE_GATE_MAX = max_conns
        return _SQLITE_GATE, timeout_s


def _get_pg_pool():
    global _PG_POOL, _PG_POOL_KEY
    from psycopg_pool import ConnectionPool

    db_url = get_database_url()
    max_conns, timeout_s = _pool_limits()
    desired_key = (db_url, max_conns, timeout_s)
    with _POOL_LOCK:
        if _PG_POOL is None or _PG_POOL_KEY != desired_key:
            if _PG_POOL is not None:
                _PG_POOL.close()
            _PG_POOL = ConnectionPool(
                conninfo=db_url,
                min_size=1,
                max_size=max_conns,
                timeout=timeout_s,
                kwargs={"prepare_threshold": None, "connect_timeout": 10},
            )
            _PG_POOL_KEY = desired_key
        return _PG_POOL, timeout_s


class _PgRow:
    """sqlite3.Row-compatible wrapper around a psycopg tuple result."""

    __slots__ = ("_cols", "_map", "_vals")

    def __init__(self, cols: list[str], vals: tuple[Any, ...]):
        self._cols = cols
        self._vals = vals
        self._map = dict(zip(cols, vals, strict=True))

    def keys(self) -> list[str]:
        return self._cols

    def __iter__(self):
        return iter(self._vals)

    def __len__(self) -> int:
        return len(self._vals)

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, (int, slice)):
            return self._vals[key]
        return self._map[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._map.get(key, default)


def _translate_sql(sql: str) -> str:
    """Convert SQLite '?' placeholders and datetime('now') to PostgreSQL syntax."""
    sql = re.sub(
        r"datetime\(\s*'now'\s*\)",
        "to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')",
        sql,
        flags=re.IGNORECASE,
    )
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PgCursorWrapper:
    def __init__(self, raw_cur):
        self._cur = raw_cur
        self.lastrowid: int | None = None
        self.rowcount: int = getattr(raw_cur, "rowcount", -1)

    def _cols(self) -> list[str]:
        desc = self._cur.description
        return [d.name for d in desc] if desc else []

    def fetchone(self) -> _PgRow | None:
        row = self._cur.fetchone()
        if row is None:
            return None
        return _PgRow(self._cols(), tuple(row))

    def fetchall(self) -> list[_PgRow]:
        rows = self._cur.fetchall()
        cols = self._cols()
        return [_PgRow(cols, tuple(r)) for r in rows]


class _PgConnWrapper:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> _PgCursorWrapper:
        pg_sql = _translate_sql(sql).strip()
        is_insert = bool(re.match(r"^\s*insert\s+into\b", pg_sql, re.IGNORECASE))
        skip_returning = bool(
            re.match(r"^\s*insert\s+into\s+(app_settings|email_deliveries)\b", pg_sql, re.IGNORECASE)
        )
        wants_id = is_insert and not skip_returning and "returning" not in pg_sql.lower()
        if wants_id:
            pg_sql = pg_sql.rstrip(";") + " RETURNING id"

        cur = self._conn.cursor()
        if params is None:
            cur.execute(pg_sql)
        else:
            cur.execute(pg_sql, tuple(params))

        wrapped = _PgCursorWrapper(cur)
        if wants_id:
            row = cur.fetchone()
            if row:
                wrapped.lastrowid = row[0]
        return wrapped

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> None:
        pg_sql = _translate_sql(sql)
        cur = self._conn.cursor()
        cur.executemany(pg_sql, [tuple(p) for p in seq_of_params])

    def executescript(self, script: str) -> None:
        cur = self._conn.cursor()
        for stmt in script.split(";"):
            s = stmt.strip()
            if s:
                cur.execute(_translate_sql(s))


@contextmanager
def get_conn():
    if is_postgres():
        from psycopg_pool import PoolTimeout

        pool, timeout_s = _get_pg_pool()
        try:
            with pool.connection(timeout=timeout_s) as raw_conn:
                try:
                    yield _PgConnWrapper(raw_conn)
                    raw_conn.commit()
                except Exception:
                    raw_conn.rollback()
                    raise
        except PoolTimeout as exc:
            raise DatabasePoolExhaustedError("Database connection pool exhausted.") from exc
        return

    gate, timeout_s = _get_sqlite_gate()
    if not gate.acquire(timeout=timeout_s):
        raise DatabasePoolExhaustedError("Database connection pool exhausted.")

    conn: sqlite3.Connection | None = None
    try:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        yield conn
        conn.commit()
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()
        gate.release()


POSTGRES_DDL = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT UNIQUE,
        mobile TEXT UNIQUE,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('teacher', 'handler')),
        school_name TEXT NOT NULL DEFAULT '',
        teacher_code TEXT NOT NULL DEFAULT '',
        district TEXT NOT NULL DEFAULT '',
        subject_grade TEXT NOT NULL DEFAULT '',
        years_experience INTEGER NOT NULL DEFAULT 0,
        is_verified INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS application_drives (
        id SERIAL PRIMARY KEY,
        slug TEXT NOT NULL UNIQUE,
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        summary TEXT NOT NULL,
        eligibility TEXT NOT NULL,
        deadline TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'closed')),
        is_featured INTEGER NOT NULL DEFAULT 0,
        form_fields_json TEXT NOT NULL DEFAULT '[]',
        created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS application_submissions (
        id SERIAL PRIMARY KEY,
        reference_code TEXT NOT NULL UNIQUE,
        drive_id INTEGER NOT NULL REFERENCES application_drives(id) ON DELETE CASCADE,
        teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        form_data_json TEXT NOT NULL,
        attachment_filename TEXT NOT NULL DEFAULT '',
        attachment_mime TEXT NOT NULL DEFAULT '',
        attachment_data BYTEA,
        submission_mode TEXT NOT NULL DEFAULT 'online'
            CHECK(submission_mode IN ('online', 'manual_upload')),
        status TEXT NOT NULL DEFAULT 'submitted'
            CHECK(status IN ('submitted', 'under_review', 'approved', 'needs_info', 'rejected')),
        handler_notes TEXT NOT NULL DEFAULT '',
        reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS'),
        updated_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS'),
        UNIQUE(drive_id, teacher_id)
    )
    """,
    "ALTER TABLE application_submissions ADD COLUMN IF NOT EXISTS attachment_mime TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE application_submissions ADD COLUMN IF NOT EXISTS attachment_data BYTEA",
    """
    CREATE TABLE IF NOT EXISTS announcements (
        id SERIAL PRIMARY KEY,
        title TEXT NOT NULL,
        category TEXT NOT NULL CHECK(category IN ('urgent', 'circular', 'event', 'notice')),
        summary TEXT NOT NULL,
        content TEXT NOT NULL,
        is_pinned INTEGER NOT NULL DEFAULT 0,
        published_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS'),
        author_id INTEGER REFERENCES users(id) ON DELETE SET NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inquiries (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        email TEXT NOT NULL,
        school_name TEXT NOT NULL DEFAULT '',
        subject TEXT NOT NULL,
        message TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved')),
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS password_resets (
        id SERIAL PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        expires_at INTEGER NOT NULL,
        used INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS app_settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS activity_log (
        id SERIAL PRIMARY KEY,
        event_type TEXT NOT NULL,
        title TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        target_role TEXT NOT NULL DEFAULT 'all',
        target_user_id INTEGER,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS email_deliveries (
        delivery_key TEXT PRIMARY KEY,
        recipient TEXT NOT NULL,
        subject TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'sent',
        attempts INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL DEFAULT to_char(timezone('UTC', now()), 'YYYY-MM-DD HH24:MI:SS')
    )
    """,
]


def init_db() -> None:
    if is_postgres():
        with get_conn() as conn:
            for stmt in POSTGRES_DDL:
                conn.execute(stmt)
        return

    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                mobile TEXT UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('teacher', 'handler')),
                school_name TEXT NOT NULL DEFAULT '',
                teacher_code TEXT NOT NULL DEFAULT '',
                district TEXT NOT NULL DEFAULT '',
                subject_grade TEXT NOT NULL DEFAULT '',
                years_experience INTEGER NOT NULL DEFAULT 0,
                is_verified INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS application_drives (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                summary TEXT NOT NULL,
                eligibility TEXT NOT NULL,
                deadline TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'closed')),
                is_featured INTEGER NOT NULL DEFAULT 0,
                form_fields_json TEXT NOT NULL DEFAULT '[]',
                created_by INTEGER REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS application_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference_code TEXT NOT NULL UNIQUE,
                drive_id INTEGER NOT NULL REFERENCES application_drives(id) ON DELETE CASCADE,
                teacher_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                form_data_json TEXT NOT NULL,
                attachment_filename TEXT NOT NULL DEFAULT '',
                attachment_mime TEXT NOT NULL DEFAULT '',
                attachment_data BLOB,
                submission_mode TEXT NOT NULL DEFAULT 'online'
                    CHECK(submission_mode IN ('online', 'manual_upload')),
                status TEXT NOT NULL DEFAULT 'submitted'
                    CHECK(status IN ('submitted', 'under_review', 'approved', 'needs_info', 'rejected')),
                handler_notes TEXT NOT NULL DEFAULT '',
                reviewed_by INTEGER REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(drive_id, teacher_id)
            );

            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('urgent', 'circular', 'event', 'notice')),
                summary TEXT NOT NULL,
                content TEXT NOT NULL,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                published_at TEXT NOT NULL DEFAULT (datetime('now')),
                author_id INTEGER REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS inquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                school_name TEXT NOT NULL DEFAULT '',
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'resolved')),
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS password_resets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at INTEGER NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                target_role TEXT NOT NULL DEFAULT 'all',
                target_user_id INTEGER,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS email_deliveries (
                delivery_key TEXT PRIMARY KEY,
                recipient TEXT NOT NULL,
                subject TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sent',
                attempts INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
            """
        )

        # Safe migrations for existing SQLite databases
        sub_cols = [r["name"] for r in conn.execute("PRAGMA table_info(application_submissions)").fetchall()]
        if "submission_mode" not in sub_cols:
            conn.execute(
                "ALTER TABLE application_submissions ADD COLUMN submission_mode TEXT NOT NULL DEFAULT 'online'"
            )
        if "attachment_mime" not in sub_cols:
            conn.execute(
                "ALTER TABLE application_submissions ADD COLUMN attachment_mime TEXT NOT NULL DEFAULT ''"
            )
        if "attachment_data" not in sub_cols:
            conn.execute("ALTER TABLE application_submissions ADD COLUMN attachment_data BLOB")

        inq_cols = [r["name"] for r in conn.execute("PRAGMA table_info(inquiries)").fetchall()]
        if "status" not in inq_cols:
            conn.execute(
                "ALTER TABLE inquiries ADD COLUMN status TEXT NOT NULL DEFAULT 'open'"
            )

        user_cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "mobile" not in user_cols:
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.executescript(
                """
                CREATE TABLE users_migrated (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    email TEXT UNIQUE,
                    mobile TEXT UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('teacher', 'handler')),
                    school_name TEXT NOT NULL DEFAULT '',
                    teacher_code TEXT NOT NULL DEFAULT '',
                    district TEXT NOT NULL DEFAULT '',
                    subject_grade TEXT NOT NULL DEFAULT '',
                    years_experience INTEGER NOT NULL DEFAULT 0,
                    is_verified INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                INSERT INTO users_migrated (
                    id, name, email, mobile, password_hash, role,
                    school_name, teacher_code, district, subject_grade,
                    years_experience, is_verified, created_at
                )
                SELECT
                    id, name, NULLIF(TRIM(email), ''), NULL, password_hash, role,
                    school_name, teacher_code, district, subject_grade,
                    years_experience, is_verified, created_at
                FROM users;
                DROP TABLE users;
                ALTER TABLE users_migrated RENAME TO users;
                """
            )
            conn.execute("PRAGMA foreign_keys = ON;")


def seed_db(hash_password_fn=None) -> None:
    """Ensure initial society loan drive and official welcome circular exist without inserting demo accounts."""
    del hash_password_fn
    with get_conn() as conn:
        ann_count = conn.execute("SELECT COUNT(*) AS cnt FROM announcements").fetchone()["cnt"]
        if ann_count == 0:
            conn.execute(
                """
                INSERT INTO announcements (title, category, summary, content, is_pinned, published_at, author_id)
                VALUES (?, ?, ?, ?, 1, datetime('now'), NULL)
                """,
                (
                    "2026 Teacher Welfare & Medical Relief Applications Now Open",
                    "urgent",
                    "Society handlers release official loan and welfare applications digitally here. Apply directly online on the website.",
                    "Welcome to the Teacher's Co-operative Society, Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214.\n\nAll official applications are released by Society Handlers under the Applications section. Verified school teachers can fill out and submit the 12-field online form directly on our website.",
                ),
            )

        drv_count = conn.execute("SELECT COUNT(*) AS cnt FROM application_drives").fetchone()["cnt"]
        if drv_count == 0:
            loan_fields = [
                {
                    "name": f["name"],
                    "label": f["label"],
                    "placeholder": f["placeholder"],
                    "type": f["type"],
                    "required": f["required"],
                }
                for f in STANDARD_APPLICANT_FIELDS
            ]
            conn.execute(
                """
                INSERT INTO application_drives
                (slug, title, category, summary, eligibility, deadline, status, is_featured, form_fields_json, created_by)
                VALUES (?, ?, ?, ?, ?, ?, 'open', 1, ?, NULL)
                """,
                (
                    "teacher-cooperative-loan-application",
                    "Co-operative Personal & Emergency Teacher Loan",
                    "Loan Applications",
                    "Apply directly online on our website using the 12-field application form with clear placeholders.",
                    "Verified active school teachers of Teacher's Co-operative Society, Chikkanayakanahalli.",
                    "2027-02-28",
                    json.dumps(loan_fields),
                ),
            )


BACKUP_TABLES = (
    "users",
    "application_drives",
    "application_submissions",
    "announcements",
    "inquiries",
    "app_settings",
    "activity_log",
)


def export_backup_payload() -> dict[str, Any]:
    """Export all core society tables as a JSON-serializable backup dictionary."""
    tables: dict[str, list[dict[str, Any]]] = {}
    with get_conn() as conn:
        tables["users"] = [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY id").fetchall()]
        tables["application_drives"] = [
            dict(r) for r in conn.execute("SELECT * FROM application_drives ORDER BY id").fetchall()
        ]
        subs: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM application_submissions ORDER BY id").fetchall():
            item = dict(r)
            raw_blob = item.pop("attachment_data", None)
            item["attachment_data_b64"] = (
                base64.b64encode(bytes(raw_blob)).decode("ascii") if raw_blob is not None else None
            )
            subs.append(item)
        tables["application_submissions"] = subs
        tables["announcements"] = [
            dict(r) for r in conn.execute("SELECT * FROM announcements ORDER BY id").fetchall()
        ]
        tables["inquiries"] = [dict(r) for r in conn.execute("SELECT * FROM inquiries ORDER BY id").fetchall()]
        tables["app_settings"] = [dict(r) for r in conn.execute("SELECT * FROM app_settings ORDER BY key").fetchall()]
        tables["activity_log"] = [dict(r) for r in conn.execute("SELECT * FROM activity_log ORDER BY id").fetchall()]

    return {
        "format_version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "tables": tables,
    }


def restore_backup_payload(payload: dict[str, Any]) -> dict[str, int]:
    """Atomically restore a JSON backup into the active database."""
    if not isinstance(payload, dict) or payload.get("format_version") != 1:
        raise ValueError("Unsupported or invalid backup format_version.")
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("Backup JSON missing 'tables' object.")
    for required_tbl in ("users", "application_drives", "application_submissions", "announcements", "inquiries"):
        if not isinstance(tables.get(required_tbl), list):
            raise ValueError(f"Backup JSON missing table list '{required_tbl}'.")

    pg = is_postgres()
    counts: dict[str, int] = {}

    with get_conn() as conn:
        for tbl in (
            "email_deliveries",
            "activity_log",
            "password_resets",
            "application_submissions",
            "announcements",
            "application_drives",
            "inquiries",
            "app_settings",
            "users",
        ):
            conn.execute(f"DELETE FROM {tbl}")

        for u in tables["users"]:
            conn.execute(
                """
                INSERT INTO users
                (id, name, email, mobile, password_hash, role, school_name, teacher_code,
                 district, subject_grade, years_experience, is_verified, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    u["id"],
                    u["name"],
                    u.get("email"),
                    u.get("mobile"),
                    u["password_hash"],
                    u["role"],
                    u.get("school_name", ""),
                    u.get("teacher_code", ""),
                    u.get("district", ""),
                    u.get("subject_grade", ""),
                    u.get("years_experience", 0),
                    u.get("is_verified", 0),
                    u["created_at"],
                ),
            )
        counts["users"] = len(tables["users"])

        for d in tables["application_drives"]:
            conn.execute(
                """
                INSERT INTO application_drives
                (id, slug, title, category, summary, eligibility, deadline, status,
                 is_featured, form_fields_json, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    d["id"],
                    d["slug"],
                    d["title"],
                    d["category"],
                    d["summary"],
                    d["eligibility"],
                    d["deadline"],
                    d.get("status", "open"),
                    d.get("is_featured", 0),
                    d.get("form_fields_json", "[]"),
                    d.get("created_by"),
                    d["created_at"],
                ),
            )
        counts["application_drives"] = len(tables["application_drives"])

        for s in tables["application_submissions"]:
            b64 = s.get("attachment_data_b64")
            blob = base64.b64decode(b64.encode("ascii")) if b64 else None
            conn.execute(
                """
                INSERT INTO application_submissions
                (id, reference_code, drive_id, teacher_id, form_data_json,
                 attachment_filename, attachment_mime, attachment_data, submission_mode,
                 status, handler_notes, reviewed_by, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    s["id"],
                    s["reference_code"],
                    s["drive_id"],
                    s["teacher_id"],
                    s["form_data_json"],
                    s.get("attachment_filename", ""),
                    s.get("attachment_mime", ""),
                    blob,
                    s.get("submission_mode", "online"),
                    s.get("status", "submitted"),
                    s.get("handler_notes", ""),
                    s.get("reviewed_by"),
                    s["created_at"],
                    s["updated_at"],
                ),
            )
        counts["application_submissions"] = len(tables["application_submissions"])

        for a in tables["announcements"]:
            conn.execute(
                """
                INSERT INTO announcements
                (id, title, category, summary, content, is_pinned, published_at, author_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    a["id"],
                    a["title"],
                    a["category"],
                    a["summary"],
                    a["content"],
                    a.get("is_pinned", 0),
                    a["published_at"],
                    a.get("author_id"),
                ),
            )
        counts["announcements"] = len(tables["announcements"])

        for q in tables["inquiries"]:
            conn.execute(
                """
                INSERT INTO inquiries
                (id, name, email, school_name, subject, message, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    q["id"],
                    q["name"],
                    q["email"],
                    q.get("school_name", ""),
                    q["subject"],
                    q["message"],
                    q.get("status", "open"),
                    q["created_at"],
                ),
            )
        counts["inquiries"] = len(tables["inquiries"])

        settings_rows = tables.get("app_settings", [])
        for st in settings_rows:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?)",
                (st["key"], st.get("value", "")),
            )
        counts["app_settings"] = len(settings_rows)

        act_rows = tables.get("activity_log", [])
        for act in act_rows:
            conn.execute(
                """
                INSERT INTO activity_log
                (id, event_type, title, detail, target_role, target_user_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    act["id"],
                    act["event_type"],
                    act["title"],
                    act.get("detail", ""),
                    act.get("target_role", "all"),
                    act.get("target_user_id"),
                    act["created_at"],
                ),
            )
        counts["activity_log"] = len(act_rows)

        if pg:
            for seq_tbl in ("users", "application_drives", "application_submissions", "announcements", "inquiries", "activity_log"):
                conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{seq_tbl}', 'id'), COALESCE((SELECT MAX(id) FROM {seq_tbl}), 1), true)"
                )

    return counts
