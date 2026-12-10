from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from app.i18n import STANDARD_APPLICANT_FIELDS

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "society.db"


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def is_postgres() -> bool:
    url = get_database_url().lower()
    return url.startswith("postgresql://")


class _PgRow:
    """sqlite3.Row-compatible wrapper around a psycopg tuple result."""

    __slots__ = ("_cols", "_vals", "_map")

    def __init__(self, cols: list[str], vals: tuple[Any, ...]):
        self._cols = cols
        self._vals = vals
        self._map = dict(zip(cols, vals))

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
        skip_returning = bool(re.match(r"^\s*insert\s+into\s+app_settings\b", pg_sql, re.IGNORECASE))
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
        import psycopg

        conn = psycopg.connect(
            get_database_url(),
            prepare_threshold=None,
            connect_timeout=10,
        )
        try:
            yield _PgConnWrapper(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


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
