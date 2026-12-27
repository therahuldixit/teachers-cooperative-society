"""Zero-cost email sender using standard library smtplib with timeouts, backoff retries, and dedup."""

from __future__ import annotations

import hashlib
import os
import smtplib
import ssl
import time
from datetime import UTC, datetime
from email.message import EmailMessage

from app.db import BASE_DIR, get_conn

OUTBOX_LOG = BASE_DIR / "data" / "email_outbox.log"


def get_smtp_config() -> dict[str, str]:
    """Load SMTP settings from environment variables first, falling back to SQLite/Postgres app_settings."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM app_settings WHERE key LIKE 'smtp_%'"
        ).fetchall()
        saved = {r["key"]: r["value"] for r in rows}

    host = os.environ.get("SMTP_HOST") or saved.get("smtp_host", "")
    port = os.environ.get("SMTP_PORT") or saved.get("smtp_port", "587")
    user = os.environ.get("SMTP_USER") or saved.get("smtp_user", "")
    password = os.environ.get("SMTP_PASS") or saved.get("smtp_pass", "")
    sender = os.environ.get("SMTP_FROM") or saved.get("smtp_from", "") or user
    return {
        "smtp_host": host.strip(),
        "smtp_port": str(port).strip() or "587",
        "smtp_user": user.strip(),
        "smtp_pass": "".join(password.split()),
        "smtp_from": sender.strip(),
    }


def is_smtp_configured(cfg: dict[str, str] | None = None) -> bool:
    c = cfg or get_smtp_config()
    return bool(c.get("smtp_host") and c.get("smtp_user") and c.get("smtp_pass"))


def _is_transient_smtp_error(exc: Exception) -> bool:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500
    return isinstance(
        exc,
        (
            OSError,
            TimeoutError,
            smtplib.SMTPServerDisconnected,
            smtplib.SMTPConnectError,
            smtplib.SMTPHeloError,
        ),
    )


def _already_delivered(delivery_key: str) -> bool:
    if not delivery_key:
        return False
    with get_conn() as conn:
        row = conn.execute(
            "SELECT status FROM email_deliveries WHERE delivery_key = ?",
            (delivery_key,),
        ).fetchone()
    return bool(row and row["status"] == "sent")


def _record_delivery(delivery_key: str, recipient: str, subject: str, status: str, attempts: int) -> None:
    if not delivery_key:
        return
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO email_deliveries (delivery_key, recipient, subject, status, attempts)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(delivery_key) DO UPDATE SET
                status = excluded.status,
                attempts = excluded.attempts
            """,
            (delivery_key, recipient, subject, status, attempts),
        )


def _deliver_once(cfg: dict[str, str], msg: EmailMessage, timeout: float) -> None:
    port = int(cfg["smtp_port"] or 587)
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(cfg["smtp_host"], port, context=context, timeout=timeout) as server:
            server.login(cfg["smtp_user"], cfg["smtp_pass"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(cfg["smtp_host"], port, timeout=timeout) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(cfg["smtp_user"], cfg["smtp_pass"])
            server.send_message(msg)


def send_email(
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str = "",
    *,
    idempotency_key: str = "",
    max_retries: int | None = None,
    base_backoff: float | None = None,
    timeout: float | None = None,
) -> tuple[bool, str]:
    """Send an email via SMTP with timeouts, exponential backoff retries, and duplicate protection.

    Returns (sent_via_smtp, detail_message).
    """
    if idempotency_key and _already_delivered(idempotency_key):
        return True, "Duplicate delivery prevented (already sent)."

    cfg = get_smtp_config()
    if not is_smtp_configured(cfg):
        OUTBOX_LOG.parent.mkdir(parents=True, exist_ok=True)
        entry = (
            f"=== {datetime.now(UTC).isoformat()} ===\n"
            f"TO: {to_email}\nSUBJECT: {subject}\n{text_body}\n\n"
        )
        with OUTBOX_LOG.open("a", encoding="utf-8") as fh:
            fh.write(entry)
        return False, "SMTP not configured yet; message logged locally to data/email_outbox.log."

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["smtp_from"] or cfg["smtp_user"]
    msg["To"] = to_email
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    eff_timeout = float(timeout if timeout is not None else os.environ.get("SMTP_TIMEOUT", "10.0"))
    eff_retries = max(1, int(max_retries if max_retries is not None else os.environ.get("SMTP_MAX_RETRIES", "3")))
    eff_backoff = max(0.0, float(base_backoff if base_backoff is not None else os.environ.get("SMTP_RETRY_DELAY", "0.5")))

    last_exc: Exception | None = None
    for attempt in range(eff_retries):
        try:
            _deliver_once(cfg, msg, timeout=eff_timeout)
            _record_delivery(idempotency_key, to_email, subject, "sent", attempt + 1)
            return True, "Sent via SMTP."
        except Exception as exc:
            last_exc = exc
            if not _is_transient_smtp_error(exc) or attempt >= eff_retries - 1:
                raise
            time.sleep(eff_backoff * (2**attempt))

    if last_exc is not None:
        raise last_exc
    return False, "SMTP send did not complete."


def send_password_reset_email(
    to_email: str, user_name: str, reset_url: str, local_fallback_url: str = ""
) -> tuple[bool, str]:
    subject = "Password Reset Request — Teacher's Co-operative Society"
    fallback_text = (
        f"\nOr on the same host computer directly:\n{local_fallback_url}\n"
        if local_fallback_url and local_fallback_url != reset_url
        else ""
    )
    fallback_html = (
        f'<p style="font-size:12px;color:#bbbbbb;word-break:break-all;">On the same computer directly:<br>{local_fallback_url}</p>'
        if local_fallback_url and local_fallback_url != reset_url
        else ""
    )
    text_body = (
        f"Hello {user_name},\n\n"
        "We received a request to reset your password for the Teacher's Co-operative Society "
        "(Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214).\n\n"
        f"Click the link below to set a new password (valid for 30 minutes):\n{reset_url}\n"
        f"{fallback_text}\n"
        "If you did not request this reset, you can safely ignore this email.\n"
    )
    html_body = f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#121212;color:#ffffff;border:1px solid #fa2044;">
        <h2 style="margin:0 0 12px;color:#fa2044;">Teacher's Co-operative Society</h2>
        <p style="font-size:13px;color:#cccccc;margin:0 0 18px;">Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214</p>
        <p>Hello <strong>{user_name}</strong>,</p>
        <p>We received a request to reset your account password. Click the button below within <strong>30 minutes</strong> to choose a new password:</p>
        <p style="margin:24px 0;">
            <a href="{reset_url}" style="display:inline-block;padding:12px 24px;background:#fa2044;color:#ffffff;text-decoration:none;font-weight:bold;">Reset Password</a>
        </p>
        <p style="font-size:12px;color:#bbbbbb;word-break:break-all;">Or copy this link into your browser:<br>{reset_url}</p>
        {fallback_html}
        <p style="font-size:12px;color:#999999;margin-top:20px;">If you did not request this, please ignore this email.</p>
    </div>
    """
    idem_key = f"pwd-reset:{hashlib.sha256(reset_url.encode('utf-8')).hexdigest()[:24]}"
    return send_email(to_email, subject, text_body, html_body, idempotency_key=idem_key)


def send_submission_receipt_email(
    to_email: str, teacher_name: str, drive_title: str, ref_code: str
) -> tuple[bool, str]:
    subject = f"Application Submitted ({ref_code}) — Teacher's Co-operative Society"
    text_body = (
        f"Hello {teacher_name},\n\n"
        f"Your online application for '{drive_title}' has been submitted.\n"
        f"Reference Code: {ref_code}\n\n"
        "You can track live review status anytime from your Teacher Portal.\n"
    )
    html_body = f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#121212;color:#ffffff;border:1px solid #fa2044;">
        <h2 style="margin:0 0 8px;color:#fa2044;">Teacher's Co-operative Society</h2>
        <p style="font-size:13px;color:#cccccc;margin:0 0 18px;">Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214</p>
        <p>Hello <strong>{teacher_name}</strong>,</p>
        <p>Your online application for <strong>{drive_title}</strong> has been received cleanly.</p>
        <p style="padding:12px;background:#1d1a1a;border-left:4px solid #fa2044;font-size:15px;">
            Reference ID: <strong>{ref_code}</strong>
        </p>
        <p style="font-size:13px;color:#bbbbbb;">Track live handler remarks inside your Teacher Portal.</p>
    </div>
    """
    return send_email(
        to_email,
        subject,
        text_body,
        html_body,
        idempotency_key=f"sub-receipt:{ref_code}",
    )


def send_submission_status_email(
    to_email: str,
    teacher_name: str,
    drive_title: str,
    ref_code: str,
    new_status: str,
    handler_notes: str = "",
) -> tuple[bool, str]:
    status_disp = new_status.replace("_", " ").upper()
    subject = f"Application {status_disp} ({ref_code}) — Teacher's Co-operative Society"
    text_body = (
        f"Hello {teacher_name},\n\n"
        f"Your application {ref_code} for '{drive_title}' is now: {status_disp}.\n"
        f"Handler Remarks: {handler_notes or 'No additional remarks.'}\n"
    )
    html_body = f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#121212;color:#ffffff;border:1px solid #fa2044;">
        <h2 style="margin:0 0 8px;color:#fa2044;">Application Status Updated</h2>
        <p>Hello <strong>{teacher_name}</strong>,</p>
        <p>Your application <strong>{ref_code}</strong> ({drive_title}) has a new status:</p>
        <p style="padding:12px;background:#1d1a1a;border-left:4px solid #fa2044;font-size:16px;">
            <strong>{status_disp}</strong>
        </p>
        <p><strong>Handler Remarks:</strong> {handler_notes or '—'}</p>
    </div>
    """
    notes_digest = hashlib.sha256(handler_notes.encode("utf-8")).hexdigest()[:12]
    return send_email(
        to_email,
        subject,
        text_body,
        html_body,
        idempotency_key=f"sub-status:{ref_code}:{new_status}:{notes_digest}",
    )


def send_teacher_verified_email(to_email: str, teacher_name: str) -> tuple[bool, str]:
    subject = "Member Account Verified — Teacher's Co-operative Society"
    text_body = (
        f"Hello {teacher_name},\n\n"
        "Your Teacher's Co-operative Society profile has been verified by a Society Administrator.\n"
        "You can now apply online for all open loan and welfare applications.\n"
    )
    html_body = f"""
    <div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;background:#121212;color:#ffffff;border:1px solid #fa2044;">
        <h2 style="margin:0 0 8px;color:#22c55e;">Teacher Account Verified</h2>
        <p>Hello <strong>{teacher_name}</strong>,</p>
        <p>Your school credentials have been verified. You can now submit online applications on the society portal.</p>
    </div>
    """
    return send_email(
        to_email,
        subject,
        text_body,
        html_body,
        idempotency_key=f"teacher-verified:{to_email.strip().lower()}",
    )
