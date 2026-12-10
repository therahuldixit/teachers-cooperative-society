from unittest.mock import patch

from starlette.requests import Request

from app.auth import (
    create_session_token,
    hash_password,
    verify_password,
    verify_session_token,
)
from app.i18n import (
    CATEGORY_LABELS,
    STANDARD_APPLICANT_FIELDS,
    STATUS_LABELS,
    TRANSLATIONS,
    ZONE_LABELS,
    localize_announcement,
    localize_drive,
)
from app.main import (
    _is_valid_email,
    _normalize_mobile,
    _resolve_reset_urls,
    _slugify,
)


def test_slugify_normalization():
    assert _slugify("Teacher Co-operative Loan 2026!") == "teacher-co-operative-loan-2026"
    fallback = _slugify("   ###   ")
    assert fallback.startswith("drive-")


def test_normalize_mobile_variants():
    assert _normalize_mobile("+91 98450-12345") == "9845012345"
    assert _normalize_mobile("09845012345") == "9845012345"
    assert _normalize_mobile("9845012345") == "9845012345"
    assert len(_normalize_mobile("12345")) < 10


def test_is_valid_email_cases():
    assert _is_valid_email("teacher@gmail.com") is True
    assert _is_valid_email("a.b+1@school.edu.in") is True
    assert _is_valid_email("stalliiionn@gmailcom") is False
    assert _is_valid_email("noatsign.com") is False
    assert _is_valid_email("user @domain.com") is False
    assert _is_valid_email("") is False


def test_password_hashing_and_verification(isolated_env):
    h1 = hash_password("Secret@123")
    h2 = hash_password("Secret@123")
    assert h1 != h2
    assert "$" in h1
    assert verify_password("Secret@123", h1) is True
    assert verify_password("WrongPass!", h1) is False
    assert verify_password("Secret@123", "malformed-hash") is False


def test_session_token_roundtrip_and_tamper_rejection(isolated_env):
    tok = create_session_token(42, "handler", ttl_seconds=300)
    payload = verify_session_token(tok)
    assert payload is not None
    assert payload["uid"] == 42
    assert payload["role"] == "handler"

    b64, sig = tok.rsplit(".", 1)
    tampered_sig = ("0" if sig[0] != "0" else "1") + sig[1:]
    assert verify_session_token(f"{b64}.{tampered_sig}") is None

    expired = create_session_token(42, "handler", ttl_seconds=-10)
    assert verify_session_token(expired) is None


def test_resolve_reset_urls_lan_and_override(isolated_env, monkeypatch):
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "path": "/forgot-password",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:8000")],
        "server": ("127.0.0.1", 8000),
    }
    req = Request(scope)
    with patch("app.main._detect_lan_ip", return_value="192.168.1.50"):
        primary, fallback = _resolve_reset_urls(req, "TOK1")
    assert primary == "http://192.168.1.50:8000/reset-password?token=TOK1"
    assert fallback == "http://127.0.0.1:8000/reset-password?token=TOK1"

    monkeypatch.setenv("APP_BASE_URL", "https://society.example.org")
    primary2, fallback2 = _resolve_reset_urls(req, "TOK2")
    assert primary2 == "https://society.example.org/reset-password?token=TOK2"
    assert fallback2 == "http://127.0.0.1:8000/reset-password?token=TOK2"


def test_i18n_translation_parity_and_placeholders():
    en_keys = set(TRANSLATIONS["en"].keys())
    kn_keys = set(TRANSLATIONS["kn"].keys())
    assert en_keys == kn_keys, f"Key mismatch: en-kn={en_keys - kn_keys}, kn-en={kn_keys - en_keys}"
    assert set(STATUS_LABELS["en"].keys()) == set(STATUS_LABELS["kn"].keys())
    assert set(CATEGORY_LABELS["en"].keys()) == set(CATEGORY_LABELS["kn"].keys())
    assert set(ZONE_LABELS["en"].keys()) == set(ZONE_LABELS["kn"].keys())
    assert len(STANDARD_APPLICANT_FIELDS) >= 12

    drv = localize_drive(
        {
            "title": "Test",
            "category": "Loan Applications",
            "status": "open",
            "form_fields": [dict(STANDARD_APPLICANT_FIELDS[0])],
        },
        "kn",
    )
    assert drv["display_category"] == "ಸಾಲದ ಅರ್ಜಿಗಳು"
    assert drv["display_status"] == "ತೆರೆದಿದೆ"
    assert drv["form_fields"][0]["label"] == STANDARD_APPLICANT_FIELDS[0]["label_kn"]

    ann = localize_announcement({"category": "urgent", "title": "Notice"}, "kn")
    assert ann["display_category"] == "ತುರ್ತು"
