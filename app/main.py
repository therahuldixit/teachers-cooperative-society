import asyncio
import contextlib
import csv
import hashlib
import io
import json
import os
import re
import secrets
import smtplib
import socket
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote_plus

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.auth import (
    COOKIE_NAME,
    create_csrf_token,
    create_session_token,
    get_current_user,
    hash_password,
    validate_csrf_request,
    verify_password,
)
from app.db import (
    DatabasePoolExhaustedError,
    export_backup_payload,
    get_conn,
    init_db,
    reset_pool,
    restore_backup_payload,
    seed_db,
)
from app.i18n import (
    CATEGORY_LABELS,
    STANDARD_FIELDS_TEXT,
    STATUS_LABELS,
    SUPPORTED_LANGS,
    TRANSLATIONS,
    ZONE_LABELS,
    localize_announcement,
    localize_drive,
)
from app.mailer import (
    get_smtp_config,
    is_smtp_configured,
    send_email,
    send_password_reset_email,
    send_submission_receipt_email,
    send_submission_status_email,
    send_teacher_verified_email,
)
from app.realtime import format_sse, publish_event, register_loop, subscribe, unsubscribe

BASE_DIR = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
LANG_COOKIE = "society_lang"


@asynccontextmanager
async def lifespan(app: FastAPI):
    register_loop()
    init_db()
    seed_db(hash_password)
    yield
    reset_pool()


app = FastAPI(title="Teacher's Co-operative Society | Chikkanayakanahalli", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))


@app.exception_handler(DatabasePoolExhaustedError)
def handle_pool_exhausted(request: Request, exc: DatabasePoolExhaustedError):
    del request, exc
    return JSONResponse(
        {"detail": "Database connection pool exhausted. Please retry shortly."},
        status_code=503,
    )


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or f"drive-{secrets.token_hex(3)}"


def _normalize_mobile(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def _is_valid_email(raw: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", raw.strip()))


def _detect_lan_ip() -> str:
    """Best-effort LAN IPv4 address so mobile devices on the same Wi-Fi can open reset links."""
    with contextlib.suppress(OSError):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    with contextlib.suppress(OSError):
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    return "127.0.0.1"


def _resolve_reset_urls(request: Request, raw_token: str) -> tuple[str, str]:
    req_base = str(request.base_url).rstrip("/")
    env_base = os.environ.get("APP_BASE_URL", "").strip().rstrip("/")
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'public_base_url'").fetchone()
        saved_base = (row["value"].strip().rstrip("/") if row and row["value"] else "")

    chosen_base = env_base or saved_base or req_base
    if not env_base and not saved_base:
        host = (request.url.hostname or "").lower()
        if host in ("127.0.0.1", "localhost"):
            lan_ip = _detect_lan_ip()
            if lan_ip != "127.0.0.1":
                port_part = f":{request.url.port}" if request.url.port else ""
                chosen_base = f"{request.url.scheme}://{lan_ip}{port_part}"

    primary_url = f"{chosen_base}/reset-password?token={raw_token}"
    fallback_url = f"{req_base}/reset-password?token={raw_token}" if req_base != chosen_base else ""
    return primary_url, fallback_url


def _find_user_by_identifier(conn, identifier: str):
    ident = identifier.strip()
    if "@" in ident:
        return conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = LOWER(?)",
            (ident,),
        ).fetchone()
    mobile = _normalize_mobile(ident)
    if len(mobile) < 10:
        return None
    return conn.execute("SELECT * FROM users WHERE mobile = ?", (mobile,)).fetchone()


def _get_lang(request: Request) -> str:
    lang = request.cookies.get(LANG_COOKIE, "en")
    return lang if lang in SUPPORTED_LANGS else "en"


def _render(request: Request, template_name: str, context: dict, status_code: int = 200):
    user = get_current_user(request)
    lang = _get_lang(request)
    with get_conn() as conn:
        urgent = conn.execute(
            "SELECT id, title, category FROM announcements WHERE is_pinned = 1 ORDER BY published_at DESC LIMIT 1"
        ).fetchone()
    urgent_dict = localize_announcement(dict(urgent), lang) if urgent else None
    base_ctx = {
        "request": request,
        "user": user,
        "lang": lang,
        "t": TRANSLATIONS[lang],
        "status_labels": STATUS_LABELS[lang],
        "cat_labels": CATEGORY_LABELS[lang],
        "zone_labels": ZONE_LABELS[lang],
        "urgent_banner": urgent_dict,
        "current_path": request.url.path,
    }
    base_ctx.update(context)
    return templates.TemplateResponse(request, template_name, base_ctx, status_code=status_code)


@app.get("/set-lang/{lang}")
def set_language(lang: str, next: str = "/"):
    chosen = lang if lang in SUPPORTED_LANGS else "en"
    target = next if next.startswith("/") and not next.startswith("//") else "/"
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(LANG_COOKIE, chosen, max_age=86400 * 365, samesite="lax")
    return resp


@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# PUBLIC PAGES
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    lang = _get_lang(request)
    with get_conn() as conn:
        featured_drives = [
            localize_drive(dict(r), lang)
            for r in conn.execute(
                "SELECT * FROM application_drives WHERE status = 'open' ORDER BY is_featured DESC, id ASC LIMIT 3"
            ).fetchall()
        ]
        latest_announcements = [
            localize_announcement(dict(r), lang)
            for r in conn.execute(
                "SELECT * FROM announcements ORDER BY is_pinned DESC, published_at DESC LIMIT 4"
            ).fetchall()
        ]
        stats = {
            "open_drives": conn.execute("SELECT COUNT(*) FROM application_drives WHERE status = 'open'").fetchone()[0],
            "announcements": conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
            "teachers": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'teacher'").fetchone()[0],
        }
    return _render(
        request,
        "home.html",
        {
            "featured_drives": featured_drives,
            "latest_announcements": latest_announcements,
            "stats": stats,
        },
    )


@app.get("/about", response_class=HTMLResponse)
def about_page(request: Request):
    return _render(request, "about.html", {})


@app.get("/announcements", response_class=HTMLResponse)
def announcements_page(request: Request, category: str = "all", q: str = ""):
    lang = _get_lang(request)
    sql = "SELECT a.*, u.name AS author_name FROM announcements a LEFT JOIN users u ON a.author_id = u.id WHERE 1=1"
    params = []
    if category and category != "all":
        sql += " AND a.category = ?"
        params.append(category)
    if q.strip():
        sql += " AND (a.title LIKE ? OR a.summary LIKE ? OR a.content LIKE ?)"
        term = f"%{q.strip()}%"
        params.extend([term, term, term])
    sql += " ORDER BY a.is_pinned DESC, a.published_at DESC"
    with get_conn() as conn:
        items = [localize_announcement(dict(r), lang) for r in conn.execute(sql, params).fetchall()]
    return _render(
        request,
        "announcements.html",
        {"announcements": items, "selected_category": category, "search_query": q},
    )


@app.get("/announcements/{ann_id}", response_class=HTMLResponse)
def announcement_detail(request: Request, ann_id: int):
    lang = _get_lang(request)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT a.*, u.name AS author_name FROM announcements a LEFT JOIN users u ON a.author_id = u.id WHERE a.id = ?",
            (ann_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Announcement not found")
    return _render(request, "announcement_detail.html", {"item": localize_announcement(dict(row), lang)})


@app.get("/applications", response_class=HTMLResponse)
def applications_page(request: Request, status: str = "all", category: str = "all"):
    lang = _get_lang(request)
    sql = "SELECT * FROM application_drives WHERE 1=1"
    params = []
    if status in ("open", "closed"):
        sql += " AND status = ?"
        params.append(status)
    if category and category != "all":
        sql += " AND category = ?"
        params.append(category)
    sql += " ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END, is_featured DESC, deadline ASC"
    with get_conn() as conn:
        drives = [localize_drive(dict(r), lang) for r in conn.execute(sql, params).fetchall()]
        categories = [
            r[0]
            for r in conn.execute("SELECT DISTINCT category FROM application_drives ORDER BY category").fetchall()
        ]
    return _render(
        request,
        "applications.html",
        {
            "drives": drives,
            "categories": categories,
            "selected_status": status,
            "selected_category": category,
        },
    )


@app.get("/applications/{drive_id}", response_class=HTMLResponse)
def application_detail(request: Request, drive_id: int, msg: str = "", err: str = ""):
    user = get_current_user(request)
    lang = _get_lang(request)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM application_drives WHERE id = ?", (drive_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Application drive not found")
        drive = dict(row)
        drive["form_fields"] = json.loads(drive["form_fields_json"] or "[]")
        drive = localize_drive(drive, lang)
        existing_submission = None
        if user:
            sub = conn.execute(
                "SELECT * FROM application_submissions WHERE drive_id = ? AND teacher_id = ?",
                (drive_id, user["id"]),
            ).fetchone()
            if sub:
                existing_submission = dict(sub)
    return _render(
        request,
        "application_detail.html",
        {
            "drive": drive,
            "existing_submission": existing_submission,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/applications/{drive_id}/apply")
async def submit_application(request: Request, drive_id: int, background_tasks: BackgroundTasks):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url=f"/login?next=/applications/{drive_id}", status_code=303)
    if user["role"] != "teacher":
        return RedirectResponse(
            url=f"/applications/{drive_id}?err={quote_plus('Only registered school teacher accounts can submit applications.')}",
            status_code=303,
        )
    if not user["is_verified"]:
        return RedirectResponse(
            url=f"/applications/{drive_id}?err={quote_plus('Your teacher profile is awaiting Society Handler verification before applying.')}",
            status_code=303,
        )

    form = await request.form()
    with get_conn() as conn:
        drive_row = conn.execute("SELECT * FROM application_drives WHERE id = ?", (drive_id,)).fetchone()
        if not drive_row:
            raise HTTPException(status_code=404, detail="Application drive not found")
        drive = dict(drive_row)
        if drive["status"] != "open":
            return RedirectResponse(
                url=f"/applications/{drive_id}?err={quote_plus('This application drive is closed.')}",
                status_code=303,
            )

        already = conn.execute(
            "SELECT id FROM application_submissions WHERE drive_id = ? AND teacher_id = ?",
            (drive_id, user["id"]),
        ).fetchone()
        if already:
            return RedirectResponse(
                url=f"/applications/{drive_id}?err={quote_plus('You have already submitted an application for this drive.')}",
                status_code=303,
            )

        submitted_data = {}
        fields = json.loads(drive["form_fields_json"] or "[]")
        for f in fields:
            fname = f["name"]
            val = str(form.get(fname, "")).strip()
            if f.get("required") and not val:
                return RedirectResponse(
                    url=f"/applications/{drive_id}?err={quote_plus('Please fill all required placeholder fields.')}",
                    status_code=303,
                )
            submitted_data[fname] = val

        attachment_filename = ""
        attachment_mime = ""
        attachment_data = None
        upload_obj = form.get("attachment")
        if upload_obj is not None and hasattr(upload_obj, "filename") and upload_obj.filename:
            orig_name = Path(upload_obj.filename).name
            ext = Path(orig_name).suffix.lower()
            if ext not in {".pdf", ".png", ".jpg", ".jpeg", ".docx"}:
                return RedirectResponse(
                    url=f"/applications/{drive_id}?err={quote_plus('Uploaded documents must be PDF, PNG, JPG, or DOCX files.')}",
                    status_code=303,
                )
            content_bytes = await upload_obj.read()
            if len(content_bytes) > 5 * 1024 * 1024:
                return RedirectResponse(
                    url=f"/applications/{drive_id}?err={quote_plus('Attachment size must be under 5 MB.')}",
                    status_code=303,
                )
            safe_name = f"form_{user['id']}_{drive_id}_{secrets.token_hex(4)}{ext}"
            try:
                (UPLOAD_DIR / safe_name).write_bytes(content_bytes)
            except OSError:
                pass
            attachment_filename = safe_name
            attachment_mime = getattr(upload_obj, "content_type", "") or "application/octet-stream"
            attachment_data = content_bytes

        ref_code = f"TCS-2026-{secrets.randbelow(9000) + 1000}"
        conn.execute(
            """
            INSERT INTO application_submissions
            (reference_code, drive_id, teacher_id, form_data_json, attachment_filename, attachment_mime, attachment_data, submission_mode, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'online', 'submitted')
            """,
            (
                ref_code,
                drive_id,
                user["id"],
                json.dumps(submitted_data),
                attachment_filename,
                attachment_mime,
                attachment_data,
            ),
        )

    publish_event(
        "submission_created",
        f"New Application: {ref_code}",
        f"{user['name']} ({user['school_name']}) — {drive['title']}",
        target_role="admin",
    )
    if user.get("email"):
        background_tasks.add_task(
            send_submission_receipt_email, user["email"], user["name"], drive["title"], ref_code
        )

    return RedirectResponse(
        url=f"/portal?msg={quote_plus(f'Application submitted successfully! Reference ID: {ref_code}')}",
        status_code=303,
    )


@app.get("/contact", response_class=HTMLResponse)
def contact_page(request: Request, msg: str = "", err: str = ""):
    return _render(request, "contact.html", {"msg": msg, "err": err})


@app.post("/contact")
def submit_contact(
    name: str = Form(...),
    email: str = Form(...),
    school_name: str = Form(""),
    subject: str = Form(...),
    message: str = Form(...),
):
    if not name.strip() or not email.strip() or not message.strip():
        return RedirectResponse(url="/contact?err=Please+complete+all+required+fields.", status_code=303)
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO inquiries (name, email, school_name, subject, message) VALUES (?, ?, ?, ?, ?)",
            (name.strip(), email.strip(), school_name.strip(), subject.strip(), message.strip()),
        )
    publish_event(
        "inquiry_created",
        f"New Inquiry: {subject.strip()}",
        f"From {name.strip()} ({school_name.strip() or 'Visitor'})",
        target_role="admin",
    )
    return RedirectResponse(
        url="/contact?msg=Your+inquiry+has+been+logged+with+our+Society+Handlers.+Expect+a+response+within+24+hours.",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# AUTHENTICATION
# ---------------------------------------------------------------------------

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/portal", err: str = "", msg: str = ""):
    return _render(request, "login.html", {"next_url": next, "err": err, "msg": msg})


@app.post("/login")
def login_submit(
    identifier: str = Form(...),
    password: str = Form(...),
    next_url: str = Form("/portal"),
):
    with get_conn() as conn:
        row = _find_user_by_identifier(conn, identifier)
    if not row or not verify_password(password, row["password_hash"]):
        return RedirectResponse(url="/login?err=Invalid+email/mobile+or+password.", status_code=303)

    target = next_url if (next_url.startswith("/") and not next_url.startswith("//")) else "/portal"
    if row["role"] == "handler" and target == "/portal":
        target = "/admin/dashboard"
    token = create_session_token(row["id"], row["role"])
    resp = RedirectResponse(url=target, status_code=303)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, err: str = ""):
    return _render(request, "register.html", {"err": err})


@app.post("/register")
def register_submit(
    name: str = Form(...),
    email: str = Form(""),
    mobile: str = Form(""),
    password: str = Form(...),
    confirm_password: str = Form(...),
    school_name: str = Form(...),
    teacher_code: str = Form(...),
    district: str = Form(...),
    subject_grade: str = Form(...),
    years_experience: int = Form(0),
):
    clean_email = email.strip() or None
    clean_mobile = _normalize_mobile(mobile) or None

    if not clean_email and not clean_mobile:
        return RedirectResponse(
            url="/register?err=Please+provide+either+an+email+address+or+a+mobile+number.",
            status_code=303,
        )
    if clean_email and not _is_valid_email(clean_email):
        return RedirectResponse(url="/register?err=Please+enter+a+valid+email+address+(e.g.+name@gmail.com).", status_code=303)
    if clean_mobile and len(clean_mobile) < 10:
        return RedirectResponse(
            url="/register?err=Please+enter+a+valid+10-digit+mobile+number.",
            status_code=303,
        )
    if len(password) < 6:
        return RedirectResponse(url="/register?err=Password+must+be+at+least+6+characters.", status_code=303)
    if password != confirm_password:
        return RedirectResponse(url="/register?err=Passwords+do+not+match.", status_code=303)

    with get_conn() as conn:
        if clean_email:
            exists_e = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (clean_email,)
            ).fetchone()
            if exists_e:
                return RedirectResponse(
                    url="/register?err=An+account+with+this+email+already+exists.",
                    status_code=303,
                )
        if clean_mobile:
            exists_m = conn.execute("SELECT id FROM users WHERE mobile = ?", (clean_mobile,)).fetchone()
            if exists_m:
                return RedirectResponse(
                    url="/register?err=An+account+with+this+mobile+number+already+exists.",
                    status_code=303,
                )

        cur = conn.execute(
            """
            INSERT INTO users
            (name, email, mobile, password_hash, role, school_name, teacher_code, district, subject_grade, years_experience, is_verified)
            VALUES (?, ?, ?, ?, 'teacher', ?, ?, ?, ?, ?, 0)
            """,
            (
                name.strip(),
                clean_email,
                clean_mobile,
                hash_password(password),
                school_name.strip(),
                teacher_code.strip(),
                district.strip(),
                subject_grade.strip(),
                max(0, years_experience),
            ),
        )
        new_id = cur.lastrowid

    publish_event(
        "teacher_registered",
        f"New Teacher Registered: {name.strip()}",
        f"{school_name.strip()} ({teacher_code.strip()})",
        target_role="admin",
    )

    token = create_session_token(new_id, "teacher")
    resp = RedirectResponse(
        url="/portal?msg=Registration+complete!+A+Society+Handler+will+verify+your+school+credentials+shortly.",
        status_code=303,
    )
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@app.get("/forgot-password", response_class=HTMLResponse)
def forgot_password_page(request: Request, msg: str = "", err: str = ""):
    return _render(
        request,
        "forgot_password.html",
        {"msg": msg, "err": err, "smtp_ready": is_smtp_configured()},
    )


@app.post("/forgot-password")
def forgot_password_submit(request: Request, identifier: str = Form(...)):
    ident = identifier.strip()
    if not ident:
        return RedirectResponse(
            url="/forgot-password?err=Please+enter+your+registered+email+or+mobile+number.",
            status_code=303,
        )

    with get_conn() as conn:
        user_row = _find_user_by_identifier(conn, ident)
        if not user_row:
            return RedirectResponse(
                url="/forgot-password?err=No+account+matches+that+email+address+or+mobile+number.+Please+check+spelling+(e.g.+@gmail.com)+or+ask+an+Admin+in+Teacher+Directory.",
                status_code=303,
            )

        if not user_row["email"]:
            return RedirectResponse(
                url="/forgot-password?err=This+account+was+created+with+a+mobile+number+only+and+has+no+email+on+file.+Please+contact+a+Society+Handler+or+update+your+email+in+the+portal.",
                status_code=303,
            )

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        expires_at = int(time.time()) + 1800
        conn.execute(
            "INSERT INTO password_resets (user_id, token_hash, expires_at) VALUES (?, ?, ?)",
            (user_row["id"], token_hash, expires_at),
        )

    reset_url, fallback_url = _resolve_reset_urls(request, raw_token)

    try:
        sent_smtp, _ = send_password_reset_email(user_row["email"], user_row["name"], reset_url, fallback_url)
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        return RedirectResponse(
            url=f"/forgot-password?err={quote_plus(f'Could not send reset email ({exc}). Please check Email & SMTP Setup in Admin Panel.')}",
            status_code=303,
        )

    if sent_smtp:
        publish_event("password_reset", f"Reset Link Emailed: {user_row['name']}", user_row["email"], target_role="admin")
        return RedirectResponse(
            url="/forgot-password?msg=Password+reset+link+sent!+Please+check+your+mail+inbox+(and+spam+folder).",
            status_code=303,
        )
    publish_event("password_reset", f"Reset Link Queued (Outbox): {user_row['name']}", user_row["email"], target_role="admin")
    return RedirectResponse(
        url="/forgot-password?msg=Reset+link+generated+and+saved+in+Admin+Panel+->+Email+%26+SMTP+Setup+(Local+Outbox+Log).+Configure+free+Gmail+SMTP+there+for+direct+inbox+delivery.",
        status_code=303,
    )


@app.get("/reset-password", response_class=HTMLResponse)
def reset_password_page(request: Request, token: str = "", err: str = ""):
    valid = False
    if token.strip():
        thash = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
        with get_conn() as conn:
            row = conn.execute(
                "SELECT id, expires_at, used FROM password_resets WHERE token_hash = ?",
                (thash,),
            ).fetchone()
        if row and row["used"] == 0 and row["expires_at"] >= int(time.time()):
            valid = True
    return _render(
        request,
        "reset_password.html",
        {"token": token, "token_valid": valid, "err": err},
    )


@app.post("/reset-password")
def reset_password_submit(
    token: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
):
    if len(password) < 6:
        return RedirectResponse(
            url=f"/reset-password?token={quote_plus(token)}&err=Password+must+be+at+least+6+characters.",
            status_code=303,
        )
    if password != confirm_password:
        return RedirectResponse(
            url=f"/reset-password?token={quote_plus(token)}&err=Passwords+do+not+match.",
            status_code=303,
        )

    thash = hashlib.sha256(token.strip().encode("utf-8")).hexdigest()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, user_id, expires_at, used FROM password_resets WHERE token_hash = ?",
            (thash,),
        ).fetchone()
        if not row or row["used"] != 0 or row["expires_at"] < int(time.time()):
            return RedirectResponse(
                url="/forgot-password?err=This+password+reset+link+has+expired+or+was+already+used.+Please+request+a+new+one.",
                status_code=303,
            )
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(password), row["user_id"]),
        )
        conn.execute("UPDATE password_resets SET used = 1 WHERE id = ?", (row["id"],))

    return RedirectResponse(
        url="/login?msg=Password+updated+successfully!+Sign+in+with+your+new+password.",
        status_code=303,
    )


@app.get("/logout")
@app.post("/logout")
def logout():
    resp = RedirectResponse(url="/", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


# ---------------------------------------------------------------------------
# TEACHER PORTAL
# ---------------------------------------------------------------------------

@app.get("/portal", response_class=HTMLResponse)
def teacher_portal(request: Request, msg: str = "", err: str = ""):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login?next=/portal", status_code=303)
    if user["role"] == "handler":
        return RedirectResponse(url="/admin/dashboard", status_code=303)

    lang = _get_lang(request)
    with get_conn() as conn:
        submissions = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.*, d.title AS drive_title, d.category AS drive_category, d.deadline
                FROM application_submissions s
                JOIN application_drives d ON s.drive_id = d.id
                WHERE s.teacher_id = ?
                ORDER BY s.created_at DESC
                """,
                (user["id"],),
            ).fetchall()
        ]
        for s in submissions:
            s["form_data"] = json.loads(s["form_data_json"] or "{}")
            s["drive_title"] = localize_drive({"title": s["drive_title"], "category": s["drive_category"], "status": "open"}, lang)["title"]

        open_drives = [
            localize_drive(dict(r), lang)
            for r in conn.execute(
                "SELECT * FROM application_drives WHERE status = 'open' ORDER BY deadline ASC"
            ).fetchall()
        ]
        announcements = [
            localize_announcement(dict(r), lang)
            for r in conn.execute(
                "SELECT * FROM announcements ORDER BY is_pinned DESC, published_at DESC LIMIT 5"
            ).fetchall()
        ]

    approved_cnt = sum(1 for s in submissions if s["status"] == "approved")
    pending_cnt = sum(1 for s in submissions if s["status"] in ("submitted", "under_review", "needs_info"))

    return _render(
        request,
        "portal.html",
        {
            "submissions": submissions,
            "open_drives": open_drives,
            "announcements": announcements,
            "approved_cnt": approved_cnt,
            "pending_cnt": pending_cnt,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/portal/profile")
def update_teacher_profile(
    request: Request,
    email: str = Form(""),
    mobile: str = Form(""),
    school_name: str = Form(...),
    district: str = Form(...),
    subject_grade: str = Form(...),
    years_experience: int = Form(0),
):
    user = get_current_user(request)
    if not user or user["role"] != "teacher":
        return RedirectResponse(url="/login", status_code=303)

    clean_email = email.strip() or None
    clean_mobile = _normalize_mobile(mobile) or None
    if not clean_email and not clean_mobile:
        return RedirectResponse(url="/portal?err=Keep+at+least+an+email+or+mobile+number.", status_code=303)
    if clean_email and "@" not in clean_email:
        return RedirectResponse(url="/portal?err=Invalid+email+format.", status_code=303)
    if clean_mobile and len(clean_mobile) < 10:
        return RedirectResponse(url="/portal?err=Invalid+mobile+number.", status_code=303)

    with get_conn() as conn:
        if clean_email:
            dup_e = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = LOWER(?) AND id != ?",
                (clean_email, user["id"]),
            ).fetchone()
            if dup_e:
                return RedirectResponse(url="/portal?err=Email+already+in+use.", status_code=303)
        if clean_mobile:
            dup_m = conn.execute(
                "SELECT id FROM users WHERE mobile = ? AND id != ?",
                (clean_mobile, user["id"]),
            ).fetchone()
            if dup_m:
                return RedirectResponse(url="/portal?err=Mobile+number+already+in+use.", status_code=303)

        conn.execute(
            """
            UPDATE users SET email = ?, mobile = ?, school_name = ?, district = ?, subject_grade = ?, years_experience = ?
            WHERE id = ?
            """,
            (clean_email, clean_mobile, school_name.strip(), district.strip(), subject_grade.strip(), max(0, years_experience), user["id"]),
        )
    return RedirectResponse(url="/portal?msg=Teacher+profile+updated.", status_code=303)


@app.get("/uploads/{filename}")
def download_upload(request: Request, filename: str):
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    safe_name = Path(filename).name
    target = UPLOAD_DIR / safe_name
    with get_conn() as conn:
        sub_row = conn.execute(
            "SELECT teacher_id, attachment_mime, attachment_data FROM application_submissions WHERE attachment_filename = ?",
            (safe_name,),
        ).fetchone()

    has_db_blob = bool(sub_row and sub_row["attachment_data"] is not None)
    if not has_db_blob and not target.exists():
        raise HTTPException(status_code=404, detail="File not found")

    if user["role"] != "handler":
        if not sub_row or sub_row["teacher_id"] != user["id"]:
            raise HTTPException(status_code=403, detail="Access denied")

    if has_db_blob:
        return Response(
            content=bytes(sub_row["attachment_data"]),
            media_type=(sub_row["attachment_mime"] or "application/octet-stream"),
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
        )
    return FileResponse(path=str(target), filename=safe_name)


# ---------------------------------------------------------------------------
# REAL-TIME LIVE SNAPSHOT & SSE STREAM
# ---------------------------------------------------------------------------

@app.get("/api/live-snapshot")
def live_snapshot(request: Request):
    user = get_current_user(request)
    with get_conn() as conn:
        data = {
            "drives": conn.execute("SELECT COUNT(*) FROM application_drives").fetchone()[0],
            "open_drives": conn.execute("SELECT COUNT(*) FROM application_drives WHERE status = 'open'").fetchone()[0],
            "total_subs": conn.execute("SELECT COUNT(*) FROM application_submissions").fetchone()[0],
            "pending_subs": conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE status IN ('submitted', 'under_review', 'needs_info')"
            ).fetchone()[0],
            "announcements": conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
            "total_announcements": conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
            "total_teachers": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'teacher'").fetchone()[0],
            "unverified_teachers": conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'teacher' AND is_verified = 0"
            ).fetchone()[0],
            "pending_teachers": conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'teacher' AND is_verified = 0"
            ).fetchone()[0],
            "open_inquiries": conn.execute(
                "SELECT COUNT(*) FROM inquiries WHERE status = 'open'"
            ).fetchone()[0],
        }
        if user and user["role"] == "teacher":
            data["teacher_verified"] = bool(user["is_verified"])
            data["my_subs"] = conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE teacher_id = ?", (user["id"],)
            ).fetchone()[0]
            data["pending_cnt"] = conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE teacher_id = ? AND status IN ('submitted', 'under_review', 'needs_info')",
                (user["id"],),
            ).fetchone()[0]
            data["approved_cnt"] = conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE teacher_id = ? AND status = 'approved'",
                (user["id"],),
            ).fetchone()[0]
    return JSONResponse(data)


@app.get("/api/events/stream")
async def sse_events_stream(request: Request):
    user = get_current_user(request)
    role = user["role"] if user else "public"
    user_id = user["id"] if user else None
    queue = subscribe()

    async def event_generator():
        try:
            yield format_sse("connected", {"status": "live", "role": role})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if ev["target_role"] == "admin" and role != "handler":
                    continue
                if ev["target_role"] == "teacher" and ev["target_user_id"] not in (None, user_id):
                    continue
                yield format_sse("society_event", ev)
        finally:
            unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# SEPARATE ADMIN PANEL (/admin/*)
# ---------------------------------------------------------------------------

def _admin_exists(conn) -> bool:
    return conn.execute("SELECT COUNT(*) FROM users WHERE role = 'handler'").fetchone()[0] > 0

def _require_admin(request: Request) -> dict | None:
    user = get_current_user(request)
    if not user or user["role"] != "handler":
        return None
    return user


def _require_admin_dep(request: Request) -> dict:
    admin = _require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return admin


def _admin_render(request: Request, template_name: str, admin_page: str, context: dict):
    user = get_current_user(request)
    lang = _get_lang(request)
    with get_conn() as conn:
        counts = {
            "drives": conn.execute("SELECT COUNT(*) FROM application_drives").fetchone()[0],
            "pending_subs": conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE status IN ('submitted', 'under_review', 'needs_info')"
            ).fetchone()[0],
            "announcements": conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
            "pending_teachers": conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'teacher' AND is_verified = 0"
            ).fetchone()[0],
            "open_inquiries": conn.execute(
                "SELECT COUNT(*) FROM inquiries WHERE status = 'open'"
            ).fetchone()[0],
        }
    base_ctx = {
        "request": request,
        "user": user,
        "lang": lang,
        "t": TRANSLATIONS[lang],
        "status_labels": STATUS_LABELS[lang],
        "cat_labels": CATEGORY_LABELS[lang],
        "zone_labels": ZONE_LABELS[lang],
        "csrf_token": create_csrf_token(request.cookies.get(COOKIE_NAME, "")),
        "current_path": request.url.path,
        "admin_page": admin_page,
        "admin_counts": counts,
    }
    base_ctx.update(context)
    return templates.TemplateResponse(request, template_name, base_ctx)


@app.get("/handler")
def legacy_handler_redirect(tab: str = "dashboard"):
    mapping = {
        "submissions": "/admin/submissions",
        "drives": "/admin/applications",
        "announcements": "/admin/announcements",
        "teachers": "/admin/teachers",
        "inquiries": "/admin/inquiries",
        "smtp": "/admin/smtp",
    }
    return RedirectResponse(url=mapping.get(tab, "/admin/dashboard"), status_code=303)


@app.get("/admin")
def admin_root(request: Request):
    with get_conn() as conn:
        if not _admin_exists(conn):
            return RedirectResponse(url="/admin/setup", status_code=303)
    if _require_admin(request):
        return RedirectResponse(url="/admin/dashboard", status_code=303)
    return RedirectResponse(url="/admin/login", status_code=303)


@app.get("/admin/setup", response_class=HTMLResponse)
def admin_setup_page(request: Request, err: str = ""):
    with get_conn() as conn:
        if _admin_exists(conn):
            return RedirectResponse(url="/admin/login", status_code=303)
    return _render(request, "admin_setup.html", {"err": err})


@app.post("/admin/setup")
def admin_setup_submit(
    name: str = Form(...),
    email: str = Form(""),
    mobile: str = Form(""),
    teacher_code: str = Form("SOC-ADMIN-001"),
    password: str = Form(...),
    confirm_password: str = Form(...),
):
    with get_conn() as conn:
        if _admin_exists(conn):
            return RedirectResponse(url="/admin/login?err=Administrator+already+configured.", status_code=303)
        clean_email = email.strip() or None
        clean_mobile = _normalize_mobile(mobile) or None
        if not clean_email and not clean_mobile:
            return RedirectResponse(url="/admin/setup?err=Enter+at+least+an+email+or+mobile+number.", status_code=303)
        if clean_email and "@" not in clean_email:
            return RedirectResponse(url="/admin/setup?err=Invalid+email+address.", status_code=303)
        if clean_mobile and len(clean_mobile) < 10:
            return RedirectResponse(url="/admin/setup?err=Enter+a+valid+10-digit+mobile+number.", status_code=303)
        if len(password) < 6:
            return RedirectResponse(url="/admin/setup?err=Password+must+be+at+least+6+characters.", status_code=303)
        if password != confirm_password:
            return RedirectResponse(url="/admin/setup?err=Passwords+do+not+match.", status_code=303)

        cur = conn.execute(
            """
            INSERT INTO users
            (name, email, mobile, password_hash, role, school_name, teacher_code, district, subject_grade, years_experience, is_verified)
            VALUES (?, ?, ?, ?, 'handler', ?, ?, 'Central Zone', 'Chief Society Administrator', 0, 1)
            """,
            (name.strip(), clean_email, clean_mobile, hash_password(password), "Teacher's Co-operative Society HQ", teacher_code.strip()),
        )
        new_admin_id = cur.lastrowid
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('admin_personalized', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
        )

    publish_event("admin_setup", f"Administrator Account Created: {name.strip()}", "Live production console ready.", target_role="admin")
    token = create_session_token(new_admin_id, "handler")
    resp = RedirectResponse(url="/admin/dashboard?msg=Administrator+account+created+and+live+console+ready.", status_code=303)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@app.get("/admin/login", response_class=HTMLResponse)
def admin_login_page(request: Request, msg: str = "", err: str = ""):
    with get_conn() as conn:
        if not _admin_exists(conn):
            return RedirectResponse(url="/admin/setup", status_code=303)
    if _require_admin(request):
        return RedirectResponse(url="/admin/dashboard", status_code=303)
    return _render(request, "admin_login.html", {"msg": msg, "err": err})


@app.post("/admin/login")
def admin_login_submit(identifier: str = Form(...), password: str = Form(...)):
    with get_conn() as conn:
        row = _find_user_by_identifier(conn, identifier)
    if not row or not verify_password(password, row["password_hash"]):
        return RedirectResponse(url="/admin/login?err=Invalid+admin+credentials.", status_code=303)
    if row["role"] != "handler":
        return RedirectResponse(
            url="/admin/login?err=This+separate+panel+is+restricted+to+Society+Handlers/Admins+only.",
            status_code=303,
        )
    token = create_session_token(row["id"], row["role"])
    resp = RedirectResponse(url="/admin/dashboard", status_code=303)
    resp.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=86400 * 7)
    return resp


@app.get("/admin/logout")
def admin_logout():
    resp = RedirectResponse(url="/admin/login?msg=Signed+out+of+Admin+Panel.", status_code=303)
    resp.delete_cookie(COOKIE_NAME)
    return resp


@app.get("/admin/dashboard", response_class=HTMLResponse)
def admin_dashboard(request: Request, msg: str = "", err: str = ""):
    admin = _require_admin(request)
    if not admin:
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    with get_conn() as conn:
        stats = {
            "open_drives": conn.execute("SELECT COUNT(*) FROM application_drives WHERE status = 'open'").fetchone()[0],
            "total_subs": conn.execute("SELECT COUNT(*) FROM application_submissions").fetchone()[0],
            "pending_subs": conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE status IN ('submitted', 'under_review', 'needs_info')"
            ).fetchone()[0],
            "total_teachers": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'teacher'").fetchone()[0],
            "unverified_teachers": conn.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'teacher' AND is_verified = 0"
            ).fetchone()[0],
            "total_announcements": conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0],
            "open_inquiries": conn.execute("SELECT COUNT(*) FROM inquiries WHERE status = 'open'").fetchone()[0],
        }
        recent_subs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT s.id, s.reference_code, s.status, s.created_at,
                       d.title AS drive_title, d.category AS drive_category,
                       u.name AS teacher_name, u.school_name
                FROM application_submissions s
                JOIN application_drives d ON s.drive_id = d.id
                JOIN users u ON s.teacher_id = u.id
                ORDER BY s.created_at DESC LIMIT 6
                """
            ).fetchall()
        ]
        pending_teachers = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM users WHERE role = 'teacher' AND is_verified = 0 ORDER BY created_at DESC LIMIT 6"
            ).fetchall()
        ]
        recent_activity = [
            dict(r)
            for r in conn.execute("SELECT * FROM activity_log ORDER BY id DESC LIMIT 10").fetchall()
        ]
    return _admin_render(
        request,
        "admin_dashboard.html",
        "dashboard",
        {
            "stats": stats,
            "recent_subs": recent_subs,
            "pending_teachers": pending_teachers,
            "recent_activity": recent_activity,
            "smtp_configured": is_smtp_configured(),
            "msg": msg,
            "err": err,
        },
    )


@app.get("/admin/applications", response_class=HTMLResponse)
def admin_applications(request: Request, msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    lang = _get_lang(request)
    with get_conn() as conn:
        drives = [
            localize_drive(dict(r), lang)
            for r in conn.execute("SELECT * FROM application_drives ORDER BY id DESC").fetchall()
        ]
        for d in drives:
            d["sub_count"] = conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE drive_id = ?", (d["id"],)
            ).fetchone()[0]
    return _admin_render(
        request,
        "admin_applications.html",
        "applications",
        {
            "drives": drives,
            "standard_fields_text": STANDARD_FIELDS_TEXT,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/admin/applications/create", dependencies=[Depends(_require_admin_dep)])
@app.post("/handler/drives/create", dependencies=[Depends(_require_admin_dep)])
def admin_create_drive(
    request: Request,
    title: str = Form(...),
    category: str = Form(...),
    summary: str = Form(...),
    eligibility: str = Form(...),
    deadline: str = Form(...),
    is_featured: str | None = Form(None),
    field_labels: str = Form(""),
):
    handler = _require_admin(request)
    if not handler:
        raise HTTPException(status_code=403, detail="Admin access required")

    custom_fields = []
    seen_names = set()
    for idx, raw_line in enumerate(field_labels.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split("|")]
        label = parts[0]
        if not label:
            continue
        placeholder = parts[1] if len(parts) > 1 and parts[1] else f"Enter {label}"
        ftype = parts[2].lower() if len(parts) > 2 and parts[2].lower() in ("text", "number", "textarea") else (
            "textarea" if any(k in label.lower() for k in ("summary", "statement", "purpose", "address")) else "text"
        )
        base_name = _slugify(label).replace("-", "_")
        fname = base_name if base_name not in seen_names else f"{base_name}_{idx}"
        seen_names.add(fname)
        custom_fields.append(
            {
                "name": fname,
                "label": label,
                "placeholder": placeholder,
                "type": ftype,
                "required": True,
            }
        )

    if len(custom_fields) < 10:
        return RedirectResponse(
            url="/admin/applications?err=Minimum+10+application+fields+with+placeholders+are+required.",
            status_code=303,
        )

    slug = f"{_slugify(title)}-{secrets.token_hex(2)}"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO application_drives
            (slug, title, category, summary, eligibility, deadline, status, is_featured, form_fields_json, created_by)
            VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?, ?)
            """,
            (
                slug,
                title.strip(),
                category.strip(),
                summary.strip(),
                eligibility.strip(),
                deadline.strip(),
                1 if is_featured else 0,
                json.dumps(custom_fields),
                handler["id"],
            ),
        )
    publish_event(
        "drive_created",
        f"New Application Released: {title.strip()}",
        f"{category.strip()} — Deadline {deadline.strip()}",
        target_role="all",
    )
    return RedirectResponse(
        url="/admin/applications?msg=New+application+released+to+teachers.",
        status_code=303,
    )


@app.post("/admin/applications/{drive_id}/toggle")
@app.post("/handler/drives/{drive_id}/toggle")
def admin_toggle_drive(request: Request, drive_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM application_drives WHERE id = ?", (drive_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Drive not found")
        new_status = "closed" if row["status"] == "open" else "open"
        conn.execute("UPDATE application_drives SET status = ? WHERE id = ?", (new_status, drive_id))
    return RedirectResponse(url="/admin/applications?msg=Application+status+updated.", status_code=303)


@app.post("/admin/applications/{drive_id}/feature")
def admin_feature_drive(request: Request, drive_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        row = conn.execute("SELECT is_featured FROM application_drives WHERE id = ?", (drive_id,)).fetchone()
        if row:
            conn.execute("UPDATE application_drives SET is_featured = ? WHERE id = ?", (0 if row["is_featured"] else 1, drive_id))
    return RedirectResponse(url="/admin/applications?msg=Homepage+spotlight+updated.", status_code=303)


@app.post("/admin/applications/{drive_id}/delete")
@app.post("/handler/drives/{drive_id}/delete")
def admin_delete_drive(request: Request, drive_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        conn.execute("DELETE FROM application_drives WHERE id = ?", (drive_id,))
    return RedirectResponse(url="/admin/applications?msg=Application+deleted.", status_code=303)


@app.get("/admin/submissions", response_class=HTMLResponse)
def admin_submissions(
    request: Request,
    drive_id: str = "all",
    status: str = "all",
    q: str = "",
    msg: str = "",
    err: str = "",
):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    lang = _get_lang(request)
    sql = """
        SELECT s.*, d.title AS drive_title, d.category AS drive_category,
               u.name AS teacher_name, u.email AS teacher_email, u.mobile AS teacher_mobile,
               u.school_name, u.teacher_code, u.district
        FROM application_submissions s
        JOIN application_drives d ON s.drive_id = d.id
        JOIN users u ON s.teacher_id = u.id
        WHERE 1=1
    """
    params = []
    if drive_id != "all" and drive_id.isdigit():
        sql += " AND s.drive_id = ?"
        params.append(int(drive_id))
    if status in ("submitted", "under_review", "approved", "needs_info", "rejected"):
        sql += " AND s.status = ?"
        params.append(status)
    if q.strip():
        term = f"%{q.strip()}%"
        sql += " AND (s.reference_code LIKE ? OR u.name LIKE ? OR u.teacher_code LIKE ? OR u.school_name LIKE ?)"
        params.extend([term, term, term, term])
    sql += " ORDER BY s.created_at DESC"

    with get_conn() as conn:
        submissions = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for s in submissions:
            s["form_data"] = json.loads(s["form_data_json"] or "{}")
            s["drive_title"] = localize_drive({"title": s["drive_title"], "category": s["drive_category"], "status": "open"}, lang)["title"]
        drives = [dict(r) for r in conn.execute("SELECT id, title FROM application_drives ORDER BY id DESC").fetchall()]

    return _admin_render(
        request,
        "admin_submissions.html",
        "submissions",
        {
            "submissions": submissions,
            "drives": drives,
            "selected_drive": drive_id,
            "selected_status": status,
            "search_query": q,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/admin/submissions/{sub_id}/review", dependencies=[Depends(_require_admin_dep)])
@app.post("/handler/submissions/{sub_id}/review", dependencies=[Depends(_require_admin_dep)])
def admin_review_submission(
    request: Request,
    sub_id: int,
    background_tasks: BackgroundTasks,
    status: str = Form(...),
    handler_notes: str = Form(""),
):
    handler = _require_admin(request)
    if not handler:
        raise HTTPException(status_code=403, detail="Admin access required")
    if status not in ("submitted", "under_review", "approved", "needs_info", "rejected"):
        raise HTTPException(status_code=400, detail="Invalid status")
    with get_conn() as conn:
        sub_info = conn.execute(
            """
            SELECT s.reference_code, s.teacher_id, d.title AS drive_title,
                   u.name AS teacher_name, u.email AS teacher_email
            FROM application_submissions s
            JOIN application_drives d ON s.drive_id = d.id
            JOIN users u ON s.teacher_id = u.id
            WHERE s.id = ?
            """,
            (sub_id,),
        ).fetchone()
        conn.execute(
            """
            UPDATE application_submissions
            SET status = ?, handler_notes = ?, reviewed_by = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (status, handler_notes.strip(), handler["id"], sub_id),
        )
    if sub_info:
        publish_event(
            "submission_reviewed",
            f"Application {sub_info['reference_code']} — {status.replace('_', ' ').upper()}",
            handler_notes.strip() or sub_info["drive_title"],
            target_role="teacher",
            target_user_id=sub_info["teacher_id"],
        )
        if sub_info["teacher_email"]:
            background_tasks.add_task(
                send_submission_status_email,
                sub_info["teacher_email"],
                sub_info["teacher_name"],
                sub_info["drive_title"],
                sub_info["reference_code"],
                status,
                handler_notes.strip(),
            )
    return RedirectResponse(url="/admin/submissions?msg=Submission+review+saved.", status_code=303)


@app.get("/admin/submissions/export")
@app.get("/handler/submissions/export")
def admin_export_submissions_csv(request: Request):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.reference_code, d.title AS drive_title, s.submission_mode, u.name AS teacher_name,
                   u.teacher_code, u.school_name, u.district, s.status, s.handler_notes, s.created_at
            FROM application_submissions s
            JOIN application_drives d ON s.drive_id = d.id
            JOIN users u ON s.teacher_id = u.id
            ORDER BY s.created_at DESC
            """
        ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Reference", "Application Drive", "Mode", "Teacher Name", "Teacher Code", "School", "District", "Status", "Handler Notes", "Submitted At"])
    for r in rows:
        writer.writerow(list(r))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=society_submissions.csv"},
    )


@app.get("/admin/announcements", response_class=HTMLResponse)
def admin_announcements(request: Request, msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    lang = _get_lang(request)
    with get_conn() as conn:
        announcements = [
            localize_announcement(dict(r), lang)
            for r in conn.execute("SELECT * FROM announcements ORDER BY is_pinned DESC, published_at DESC").fetchall()
        ]
    return _admin_render(
        request,
        "admin_announcements.html",
        "announcements",
        {"announcements": announcements, "msg": msg, "err": err},
    )


@app.post("/admin/announcements/create", dependencies=[Depends(_require_admin_dep)])
@app.post("/handler/announcements/create", dependencies=[Depends(_require_admin_dep)])
def admin_create_announcement(
    request: Request,
    title: str = Form(...),
    category: str = Form(...),
    summary: str = Form(...),
    content: str = Form(...),
    is_pinned: str | None = Form(None),
):
    handler = _require_admin(request)
    if not handler:
        raise HTTPException(status_code=403, detail="Admin access required")
    if category not in ("urgent", "circular", "event", "notice"):
        category = "notice"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO announcements (title, category, summary, content, is_pinned, author_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (title.strip(), category, summary.strip(), content.strip(), 1 if is_pinned else 0, handler["id"]),
        )
    publish_event(
        "announcement_published",
        f"New Circular: {title.strip()}",
        summary.strip(),
        target_role="all",
    )
    return RedirectResponse(url="/admin/announcements?msg=Announcement+published+to+the+society.", status_code=303)


@app.post("/admin/announcements/{ann_id}/pin")
@app.post("/handler/announcements/{ann_id}/pin")
def admin_toggle_pin_announcement(request: Request, ann_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        row = conn.execute("SELECT is_pinned FROM announcements WHERE id = ?", (ann_id,)).fetchone()
        if row:
            conn.execute("UPDATE announcements SET is_pinned = ? WHERE id = ?", (0 if row["is_pinned"] else 1, ann_id))
    return RedirectResponse(url="/admin/announcements?msg=Announcement+pin+updated.", status_code=303)


@app.post("/admin/announcements/{ann_id}/delete")
@app.post("/handler/announcements/{ann_id}/delete")
def admin_delete_announcement(request: Request, ann_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        conn.execute("DELETE FROM announcements WHERE id = ?", (ann_id,))
    return RedirectResponse(url="/admin/announcements?msg=Announcement+removed.", status_code=303)


@app.get("/admin/teachers", response_class=HTMLResponse)
def admin_teachers(request: Request, status: str = "all", q: str = "", msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    sql = "SELECT * FROM users WHERE role = 'teacher'"
    params = []
    if status == "verified":
        sql += " AND is_verified = 1"
    elif status == "pending":
        sql += " AND is_verified = 0"
    if q.strip():
        term = f"%{q.strip()}%"
        sql += " AND (name LIKE ? OR email LIKE ? OR mobile LIKE ? OR school_name LIKE ? OR teacher_code LIKE ?)"
        params.extend([term, term, term, term, term])
    sql += " ORDER BY is_verified ASC, created_at DESC"

    with get_conn() as conn:
        teachers = [dict(r) for r in conn.execute(sql, params).fetchall()]
        for tch in teachers:
            tch["sub_count"] = conn.execute(
                "SELECT COUNT(*) FROM application_submissions WHERE teacher_id = ?", (tch["id"],)
            ).fetchone()[0]

    return _admin_render(
        request,
        "admin_teachers.html",
        "teachers",
        {
            "teachers": teachers,
            "selected_status": status,
            "search_query": q,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/admin/teachers/{teacher_id}/verify")
@app.post("/handler/teachers/{teacher_id}/verify")
def admin_toggle_verify_teacher(request: Request, teacher_id: int, background_tasks: BackgroundTasks):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    teacher_row = None
    new_verified = 0
    with get_conn() as conn:
        row = conn.execute(
            "SELECT is_verified, name, email FROM users WHERE id = ? AND role = 'teacher'",
            (teacher_id,),
        ).fetchone()
        if row:
            teacher_row = dict(row)
            new_verified = 0 if row["is_verified"] else 1
            conn.execute("UPDATE users SET is_verified = ? WHERE id = ?", (new_verified, teacher_id))
    if teacher_row and new_verified == 1:
        publish_event(
            "teacher_verified",
            "Teacher Account Verified",
            f"{teacher_row['name']} is now verified to apply online.",
            target_role="teacher",
            target_user_id=teacher_id,
        )
        if teacher_row.get("email"):
            background_tasks.add_task(
                send_teacher_verified_email, teacher_row["email"], teacher_row["name"]
            )
    return RedirectResponse(url="/admin/teachers?msg=Teacher+verification+status+updated.", status_code=303)


@app.post("/admin/teachers/{teacher_id}/update-contact", dependencies=[Depends(_require_admin_dep)])
def admin_update_teacher_contact(
    request: Request,
    teacher_id: int,
    email: str = Form(""),
    mobile: str = Form(""),
):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    clean_email = email.strip() or None
    clean_mobile = _normalize_mobile(mobile) or None
    if not clean_email and not clean_mobile:
        return RedirectResponse(url="/admin/teachers?err=Keep+at+least+an+email+or+mobile+number.", status_code=303)
    if clean_email and not _is_valid_email(clean_email):
        return RedirectResponse(url="/admin/teachers?err=Invalid+email+format+(must+include+domain+like+.com).", status_code=303)
    if clean_mobile and len(clean_mobile) < 10:
        return RedirectResponse(url="/admin/teachers?err=Invalid+10-digit+mobile+number.", status_code=303)
    with get_conn() as conn:
        if clean_email and conn.execute(
            "SELECT id FROM users WHERE LOWER(email) = LOWER(?) AND id != ?", (clean_email, teacher_id)
        ).fetchone():
            return RedirectResponse(url="/admin/teachers?err=Email+already+used+by+another+account.", status_code=303)
        if clean_mobile and conn.execute(
            "SELECT id FROM users WHERE mobile = ? AND id != ?", (clean_mobile, teacher_id)
        ).fetchone():
            return RedirectResponse(url="/admin/teachers?err=Mobile+already+used+by+another+account.", status_code=303)
        conn.execute(
            "UPDATE users SET email = ?, mobile = ? WHERE id = ? AND role = 'teacher'",
            (clean_email, clean_mobile, teacher_id),
        )
    publish_event("teacher_updated", "Teacher Contact Updated", clean_email or clean_mobile or "", target_role="admin")
    return RedirectResponse(url="/admin/teachers?msg=Teacher+contact+details+updated.", status_code=303)


@app.post("/admin/teachers/{teacher_id}/delete")
def admin_delete_teacher(request: Request, teacher_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        row = conn.execute("SELECT name FROM users WHERE id = ? AND role = 'teacher'", (teacher_id,)).fetchone()
        conn.execute("DELETE FROM users WHERE id = ? AND role = 'teacher'", (teacher_id,))
    if row:
        publish_event("teacher_removed", f"Teacher Removed: {row['name']}", "", target_role="admin")
    return RedirectResponse(url="/admin/teachers?msg=Teacher+account+removed.", status_code=303)


@app.get("/admin/inquiries", response_class=HTMLResponse)
def admin_inquiries(request: Request, status: str = "all", msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    sql = "SELECT * FROM inquiries WHERE 1=1"
    params = []
    if status in ("open", "resolved"):
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY CASE WHEN status='open' THEN 0 ELSE 1 END, created_at DESC"
    with get_conn() as conn:
        inquiries = [dict(r) for r in conn.execute(sql, params).fetchall()]
    return _admin_render(
        request,
        "admin_inquiries.html",
        "inquiries",
        {"inquiries": inquiries, "selected_status": status, "msg": msg, "err": err},
    )


@app.post("/admin/inquiries/{inq_id}/toggle")
def admin_toggle_inquiry(request: Request, inq_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    ev_info = None
    with get_conn() as conn:
        row = conn.execute("SELECT status, subject FROM inquiries WHERE id = ?", (inq_id,)).fetchone()
        if row:
            new_st = "resolved" if row["status"] == "open" else "open"
            conn.execute("UPDATE inquiries SET status = ? WHERE id = ?", (new_st, inq_id))
            ev_info = (new_st, row["subject"])
    if ev_info:
        publish_event("inquiry_updated", f"Inquiry Marked {ev_info[0].upper()}", ev_info[1], target_role="admin")
    return RedirectResponse(url="/admin/inquiries?msg=Inquiry+status+updated.", status_code=303)


@app.post("/admin/inquiries/{inq_id}/delete")
def admin_delete_inquiry(request: Request, inq_id: int):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        conn.execute("DELETE FROM inquiries WHERE id = ?", (inq_id,))
    return RedirectResponse(url="/admin/inquiries?msg=Inquiry+deleted.", status_code=303)


@app.get("/admin/smtp", response_class=HTMLResponse)
def admin_smtp(request: Request, msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    smtp_cfg = get_smtp_config()
    outbox_path = BASE_DIR / "data" / "email_outbox.log"
    outbox_tail = ""
    if outbox_path.exists():
        lines = outbox_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        outbox_tail = "\n".join(lines[-45:])
    with get_conn() as conn:
        pub_row = conn.execute("SELECT value FROM app_settings WHERE key = 'public_base_url'").fetchone()
        public_base_url = pub_row["value"] if pub_row else ""
    lan_ip = _detect_lan_ip()
    detected_lan_url = f"http://{lan_ip}:8000" if lan_ip != "127.0.0.1" else "http://127.0.0.1:8000"
    return _admin_render(
        request,
        "admin_smtp.html",
        "smtp",
        {
            "smtp_cfg": smtp_cfg,
            "smtp_configured": is_smtp_configured(smtp_cfg),
            "public_base_url": public_base_url,
            "detected_lan_url": detected_lan_url,
            "outbox_tail": outbox_tail,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/admin/smtp/save", dependencies=[Depends(_require_admin_dep)])
@app.post("/handler/smtp/save", dependencies=[Depends(_require_admin_dep)])
def admin_save_smtp_settings(
    request: Request,
    smtp_host: str = Form("smtp.gmail.com"),
    smtp_port: str = Form("587"),
    smtp_user: str = Form(""),
    smtp_pass: str = Form(""),
    smtp_from: str = Form(""),
    public_base_url: str = Form(""),
):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    pairs = {
        "smtp_host": smtp_host.strip(),
        "smtp_port": smtp_port.strip() or "587",
        "smtp_user": smtp_user.strip(),
        "smtp_from": smtp_from.strip() or smtp_user.strip(),
        "public_base_url": public_base_url.strip().rstrip("/"),
    }
    if smtp_pass.strip():
        pairs["smtp_pass"] = "".join(smtp_pass.split())
    with get_conn() as conn:
        for k, v in pairs.items():
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, v),
            )
    return RedirectResponse(url="/admin/smtp?msg=SMTP+email+settings+saved.", status_code=303)


@app.post("/admin/smtp/test", dependencies=[Depends(_require_admin_dep)])
@app.post("/handler/smtp/test", dependencies=[Depends(_require_admin_dep)])
def admin_test_smtp_settings(request: Request, test_to: str = Form(...)):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    try:
        sent_smtp, detail = send_email(
            test_to.strip(),
            "SMTP Test — Teacher's Co-operative Society",
            "Your zero-cost SMTP configuration is working! Password reset emails will be delivered directly to users' inboxes.",
        )
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        return RedirectResponse(
            url=f"/admin/smtp?err={quote_plus(f'SMTP test failed: {exc}')}",
            status_code=303,
        )
    if not sent_smtp:
        return RedirectResponse(
            url=f"/admin/smtp?err={quote_plus(detail)}",
            status_code=303,
        )
    return RedirectResponse(
        url=f"/admin/smtp?msg={quote_plus(f'Test email delivered to {test_to.strip()}!')}",
        status_code=303,
    )


@app.get("/admin/account", response_class=HTMLResponse)
def admin_account_page(request: Request, msg: str = "", err: str = ""):
    if not _require_admin(request):
        return RedirectResponse(url="/admin/login?err=Admin+login+required.", status_code=303)
    with get_conn() as conn:
        admins = [
            dict(r)
            for r in conn.execute("SELECT * FROM users WHERE role = 'handler' ORDER BY id ASC").fetchall()
        ]
        sample_teacher_count = conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'teacher' AND email IN ('teacher@teacherssociety.org', 'ananya.sharma@school.edu')"
        ).fetchone()[0]
    return _admin_render(
        request,
        "admin_account.html",
        "account",
        {
            "admins": admins,
            "sample_teacher_count": sample_teacher_count,
            "msg": msg,
            "err": err,
        },
    )


@app.post("/admin/account/update", dependencies=[Depends(_require_admin_dep)])
def admin_account_update(
    request: Request,
    name: str = Form(...),
    email: str = Form(""),
    mobile: str = Form(""),
    subject_grade: str = Form("Chief Society Administrator"),
    new_password: str = Form(""),
):
    admin = _require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    clean_email = email.strip() or None
    clean_mobile = _normalize_mobile(mobile) or None
    if not clean_email and not clean_mobile:
        return RedirectResponse(url="/admin/account?err=Keep+at+least+an+email+or+mobile+number.", status_code=303)
    if clean_email and "@" not in clean_email:
        return RedirectResponse(url="/admin/account?err=Invalid+email+format.", status_code=303)
    if clean_mobile and len(clean_mobile) < 10:
        return RedirectResponse(url="/admin/account?err=Invalid+10-digit+mobile+number.", status_code=303)
    if new_password.strip() and len(new_password.strip()) < 6:
        return RedirectResponse(url="/admin/account?err=Password+must+be+at+least+6+characters.", status_code=303)

    with get_conn() as conn:
        if clean_email:
            dup_e = conn.execute(
                "SELECT id FROM users WHERE LOWER(email) = LOWER(?) AND id != ?",
                (clean_email, admin["id"]),
            ).fetchone()
            if dup_e:
                return RedirectResponse(url="/admin/account?err=Email+already+in+use.", status_code=303)
        if clean_mobile:
            dup_m = conn.execute(
                "SELECT id FROM users WHERE mobile = ? AND id != ?",
                (clean_mobile, admin["id"]),
            ).fetchone()
            if dup_m:
                return RedirectResponse(url="/admin/account?err=Mobile+number+already+in+use.", status_code=303)

        if new_password.strip():
            conn.execute(
                """
                UPDATE users SET name = ?, email = ?, mobile = ?, subject_grade = ?, password_hash = ?
                WHERE id = ?
                """,
                (name.strip(), clean_email, clean_mobile, subject_grade.strip(), hash_password(new_password.strip()), admin["id"]),
            )
        else:
            conn.execute(
                """
                UPDATE users SET name = ?, email = ?, mobile = ?, subject_grade = ?
                WHERE id = ?
                """,
                (name.strip(), clean_email, clean_mobile, subject_grade.strip(), admin["id"]),
            )
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('admin_personalized', '1') ON CONFLICT(key) DO UPDATE SET value = '1'"
        )
    publish_event("admin_updated", f"Admin Profile Updated: {name.strip()}", "", target_role="admin")
    return RedirectResponse(url="/admin/account?msg=Administrator+credentials+saved.", status_code=303)


@app.post("/admin/account/add-handler", dependencies=[Depends(_require_admin_dep)])
def admin_add_handler(
    request: Request,
    name: str = Form(...),
    email: str = Form(""),
    mobile: str = Form(""),
    subject_grade: str = Form("Society Administrator"),
    password: str = Form(...),
):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    clean_email = email.strip() or None
    clean_mobile = _normalize_mobile(mobile) or None
    if not clean_email and not clean_mobile:
        return RedirectResponse(url="/admin/account?err=Enter+at+least+an+email+or+mobile+number.", status_code=303)
    if clean_email and "@" not in clean_email:
        return RedirectResponse(url="/admin/account?err=Invalid+email+format.", status_code=303)
    if clean_mobile and len(clean_mobile) < 10:
        return RedirectResponse(url="/admin/account?err=Invalid+10-digit+mobile+number.", status_code=303)
    if len(password) < 6:
        return RedirectResponse(url="/admin/account?err=Password+must+be+at+least+6+characters.", status_code=303)

    with get_conn() as conn:
        if clean_email and conn.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (clean_email,)).fetchone():
            return RedirectResponse(url="/admin/account?err=Email+already+exists.", status_code=303)
        if clean_mobile and conn.execute("SELECT id FROM users WHERE mobile = ?", (clean_mobile,)).fetchone():
            return RedirectResponse(url="/admin/account?err=Mobile+number+already+exists.", status_code=303)
        conn.execute(
            """
            INSERT INTO users
            (name, email, mobile, password_hash, role, school_name, teacher_code, district, subject_grade, years_experience, is_verified)
            VALUES (?, ?, ?, ?, 'handler', ?, ?, 'Central Zone', ?, 0, 1)
            """,
            (
                name.strip(),
                clean_email,
                clean_mobile,
                hash_password(password),
                "Teacher's Co-operative Society HQ",
                f"SOC-ADM-{secrets.randbelow(900) + 100}",
                subject_grade.strip(),
            ),
        )
    publish_event("admin_added", f"New Administrator Added: {name.strip()}", subject_grade.strip(), target_role="admin")
    return RedirectResponse(url="/admin/account?msg=New+Administrator+added.", status_code=303)


@app.post("/admin/account/delete-handler/{target_id}")
def admin_delete_handler(request: Request, target_id: int):
    admin = _require_admin(request)
    if not admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    if target_id == admin["id"]:
        return RedirectResponse(url="/admin/account?err=Cannot+remove+your+own+active+session.", status_code=303)
    with get_conn() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'handler'").fetchone()[0]
        if cnt <= 1:
            return RedirectResponse(url="/admin/account?err=At+least+one+Administrator+must+remain.", status_code=303)
        conn.execute("UPDATE application_drives SET created_by = NULL WHERE created_by = ?", (target_id,))
        conn.execute("UPDATE application_submissions SET reviewed_by = NULL WHERE reviewed_by = ?", (target_id,))
        conn.execute("UPDATE announcements SET author_id = NULL WHERE author_id = ?", (target_id,))
        conn.execute("DELETE FROM users WHERE id = ? AND role = 'handler'", (target_id,))
    return RedirectResponse(url="/admin/account?msg=Administrator+removed.", status_code=303)


@app.post("/admin/account/purge-samples", dependencies=[Depends(_require_admin_dep)])
def admin_purge_sample_accounts(request: Request):
    if not _require_admin(request):
        raise HTTPException(status_code=403, detail="Admin access required")
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM users WHERE role = 'teacher' AND email IN ('teacher@teacherssociety.org', 'ananya.sharma@school.edu')"
        )
    publish_event("samples_purged", "Legacy Sample Accounts Removed", "Database cleaned for live production.", target_role="admin")
    return RedirectResponse(url="/admin/account?msg=Sample+teacher+accounts+removed.", status_code=303)


@app.get("/admin/backup.json", dependencies=[Depends(_require_admin_dep)])
def admin_download_backup_json(request: Request, csrf_token: str = ""):
    if not validate_csrf_request(request, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token")
    payload = export_backup_payload()
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": 'attachment; filename="society_backup.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/admin/backup/restore", dependencies=[Depends(_require_admin_dep)])
async def admin_restore_backup_json(
    request: Request,
    csrf_token: str = Form(""),
    backup_file: UploadFile = File(...),
):
    if not validate_csrf_request(request, csrf_token):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token")
    raw = await backup_file.read()
    try:
        payload = json.loads(raw.decode("utf-8"))
        counts = restore_backup_payload(payload)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return RedirectResponse(
            url=f"/admin/account?err={quote_plus(f'Backup restore failed: {exc}')}",
            status_code=303,
        )
    publish_event(
        "backup_restored",
        "Database Restored from JSON Backup",
        f"Restored {counts.get('users', 0)} users, {counts.get('application_drives', 0)} drives",
        target_role="admin",
    )
    return RedirectResponse(
        url=f"/admin/account?msg={quote_plus('Backup restored successfully.')}",
        status_code=303,
    )
