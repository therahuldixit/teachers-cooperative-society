from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Request

from app.db import get_conn

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_FILE = BASE_DIR / "data" / ".session_secret"
COOKIE_NAME = "society_session"


def _get_secret() -> bytes:
    env_secret = os.environ.get("SOCIETY_SECRET")
    if env_secret:
        return env_secret.encode("utf-8")
    SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
    if SECRET_FILE.exists():
        return SECRET_FILE.read_text(encoding="utf-8").strip().encode("utf-8")
    new_secret = secrets.token_hex(32)
    SECRET_FILE.write_text(new_secret, encoding="utf-8")
    return new_secret.encode("utf-8")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"{salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, expected_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return hmac.compare_digest(derived.hex(), expected_hex)
    except (ValueError, TypeError):
        return False


def create_session_token(user_id: int, role: str, ttl_seconds: int = 86400 * 7) -> str:
    payload = {
        "uid": user_id,
        "role": role,
        "exp": int(time.time()) + ttl_seconds,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(_get_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def verify_session_token(token: str) -> dict | None:
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(_get_secret(), b64.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload = json.loads(urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
        if payload.get("exp", 0) < int(time.time()):
            return None
        return payload
    except (ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def create_csrf_token(session_token: str, ttl_seconds: int = 86400) -> str:
    """Create a session-bound HMAC-SHA256 CSRF token."""
    exp = int(time.time()) + ttl_seconds
    nonce = secrets.token_hex(12)
    msg = f"{session_token}:{nonce}:{exp}".encode()
    sig = hmac.new(_get_secret(), msg, hashlib.sha256).hexdigest()
    return f"{nonce}.{exp}.{sig}"


def verify_csrf_token(session_token: str, csrf_token: str) -> bool:
    if not session_token or not csrf_token:
        return False
    try:
        nonce, exp_str, sig = csrf_token.strip().split(".", 2)
        if int(exp_str) < int(time.time()):
            return False
        msg = f"{session_token}:{nonce}:{exp_str}".encode()
        expected = hmac.new(_get_secret(), msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, expected)
    except (ValueError, TypeError):
        return False


def validate_csrf_request(request: Request, token_candidate: str = "") -> bool:
    """Validate session-bound CSRF token and enforce same-origin headers."""
    fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site == "cross-site":
        return False

    expected_host = (request.headers.get("host") or request.url.netloc or "").split(":")[0].lower()
    for hdr_name in ("origin", "referer"):
        raw_val = (request.headers.get(hdr_name) or "").strip()
        if raw_val:
            parsed = urlparse(raw_val)
            hdr_host = (parsed.hostname or "").lower()
            if hdr_host and expected_host and hdr_host != expected_host:
                return False

    session_tok = request.cookies.get(COOKIE_NAME, "")
    candidate = token_candidate or request.headers.get("x-csrf-token") or request.query_params.get("csrf_token", "")
    return verify_csrf_token(session_tok, candidate)


def get_current_user(request: Request) -> dict | None:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    payload = verify_session_token(token)
    if not payload:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, name, email, mobile, role, school_name, teacher_code, district,
                   subject_grade, years_experience, is_verified, created_at
            FROM users WHERE id = ?
            """,
            (payload["uid"],),
        ).fetchone()
    return dict(row) if row else None
