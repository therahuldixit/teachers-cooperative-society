# Brain Log — School Teachers Society Web Application

> Living tracker for daily updates, architectural decisions, reference-design tokens, and user-requested corrections.

---

## Current Project Status
- **Phase**: Complete — `westsideelectricalnw.com` Design Restored & Verified
- **Workspace**: `e:\Society Web`
- **Reference Design**: `https://www.westsideelectricalnw.com/`
- **Approved Stack**: Python 3.14 + FastAPI + Jinja2 + SQLite (`sqlite3`) + Custom CSS (`root.css`, `dark.css`, `local.css`, `grid.css`, `animations.css`, `portal.css`)

---

## Reference Design & Environment Findings (Verified)
- **Local Runtimes**: `uv 0.11.16` with `CPython 3.14.5` & `3.15.2` (and Node.js `v24.18.0`). Using `.venv` on Python `3.14.5` for FastAPI + Uvicorn.
- **Exact Reference CSS Tokens (`westsideelectricalnw.com`)**:
  - Colors: `--primary: #fa2044`, `--primaryDark: #9b021c`, `--dark: #121212`, `--medium: #292929`, `--light: #3c3c3c`, card dark `#181616`, footer `#232323`.
  - Fonts: `Russo One` (headings `h1`, `h2`), `Barlow` / `BarlowBold` (body & UI), `Roboto` (hero subtitle), `Yellowtail` (`.neon` animated dark-mode section eyebrows).
  - Key Layout Signatures: Fixed-attachment hero with dual diagonal `clip-path` (`white-clip` + `red-clip`), staggered 4-card overlap with animated crimson triangle SVG, asymmetric about section, 3-column tiered cards with elevated `#9b021c` center card, asymmetric bento grid, 2×2 card grid over subtle texture, executive split signature section, angled `#232323` footer with floating left emblem, and Moon/Sun dark-mode toggle.
- **User Assets**:
  - Uploaded portrait image copied to `app/static/images/hero-bg.jpg` for the `#hero` background.

---

## Daily Updates Log

### 2026-12-09
- Inspected `e:\Society Web` (initially empty workspace) and verified installed toolchain.
- Fetched and analyzed `https://www.westsideelectricalnw.com/` HTML and all 5 stylesheets (`root.css`, `dark.css`, `local.css`, `grid.css`, `animations.css`) to capture exact fonts, colors, animations, and section architecture.
- Created `plan.md` and `brain.md`.
- User confirmed switching to **Python FastAPI** (monolith with server-rendered HTML/CSS/JS instead of React) for simpler single-service deployment, provided the hero background portrait image, and approved proceeding with build.
- Updated `plan.md` and `brain.md` to reflect Python 3.14 + FastAPI + Jinja2 + SQLite architecture and `hero-bg.jpg` integration.
- Built `uv` Python 3.14.5 virtual environment (`.venv`) with `fastapi`, `uvicorn`, `jinja2`, `python-multipart`, and saved `requirements.txt`.
- Built exact `westsideelectricalnw.com` design system CSS (`animations.css`, `root.css`, `dark.css`, `local.css`, `grid.css`, `portal.css`), theme/nav JS (`app.js`), custom SVGs (`logo-dark.svg`, `crest.svg`, `crest-white.svg`, `moon.svg`, `sun.svg`, `stars.svg`, `showcase-1..6.svg`), and integrated uploaded portrait (`hero-bg.jpg`).
- Built SQLite database layer (`app/db.py`), scrypt + HMAC cookie auth (`app/auth.py`), and full FastAPI server (`app/main.py`) with public showcase, teacher portal, dynamic application forms with file uploads, announcements hub, and Society Handler control desk.
- Verified all public pages (`/`, `/about`, `/applications`, `/applications/2`, `/announcements`, `/announcements/1`, `/contact`, `/login`, `/register`), static assets (`root.css`, `dark.css`, `hero-bg.jpg`), Teacher Portal login + submission flow, and Handler Desk login + CSV export via end-to-end ASGI checks.

---

## Corrections & Change Requests Log
- **2026-12-09 — Hero Background Portrait Cropping**: User reported via screenshot that Dr. Radhakrishnan's portrait (`hero-bg.jpg`) was cropped halfway down his face due to `background-size: cover` + `background-attachment: fixed` on the wide landscape hero. Updated `#hero` in `app/templates/home.html` and `app/static/css/local.css` to render the full uncropped portrait (`object-fit: contain` with a soft radial mask fade) framed cleanly on the right above the diagonal cut, and updated `#page-hero` to `background-size: auto 92%` so the entire portrait from turban to coat is visible.
- **2026-12-09 — Bilingual English / Kannada (`en` / `kn`) Support**: Added full English ↔ Kannada language switching (`GET /set-lang/{lang}` persisted via `society_lang` cookie) with an `EN | ಕನ್ನಡ` toggle in the desktop navbar and mobile header (`app/templates/base.html`, `app/static/css/portal.css`). Created `app/i18n.py` translating all UI sections, forms, statuses, categories, zones, seeded application drives (including dynamic form labels & options), seeded announcements, and localized SVG bento showcase tiles (`showcase-kn-1..6.svg`) with `Noto Sans Kannada` typography.
- **2026-12-09 — Official Society Name & Address Update**: Updated header logo text, hero headline & welcome message, contact office card, and footer across both English (`Teacher's Co-operative Society`, `Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214`) and Kannada (`ಶಿಕ್ಷಕರ ಸಹಕಾರ ಸಂಘ`, `ತಾಲ್ಲೂಕು : ಚಿಕ್ಕನಾಯಕನಹಳ್ಳಿ, ಜಿಲ್ಲೆ : ತುಮಕೂರು, ಪಿನ್ : 572214`).
- **2026-12-09 — Replace Card 1 With Loan Applications**: Replaced the first overlap card (`Welfare Grants`) with `Loan Applications` (`ಸಾಲದ ಅರ್ಜಿಗಳು`) in `app/i18n.py`, added `Loan Applications` to `CATEGORY_LABELS`, and added a bilingual Co-operative Teacher Loan application drive.
- **2026-12-09 — Full Design Pivot to `https://linear.app/`**: User requested switching completely from the previous design to `linear.app`'s visual system. Fetched and inspected `linear.app` live HTML & CSS (`#08090a` obsidian surface, `#0f1011` / `#141516` levels, `#f7f8f8` / `#8a8f98` text hierarchy, `#5e6ad2` indigo accent, `1px solid rgba(255,255,255,0.08)` hairline edge-highlighted borders, `Inter` + `JetBrains Mono` typography, `64px` glassmorphic sticky header, bento grids, changelog-style announcements, and 5-column Linear footer) while preserving all FastAPI features, Kannada/English switching, Teacher's Co-operative Society branding, and Dr. Radhakrishnan portrait.
- **2026-12-09 — Reverted to `westsideelectricalnw.com` Design**: User rejected the `linear.app` aesthetic and asked to restore the original `westsideelectricalnw.com` crimson/dark design (`#fa2044`, `#9b021c`, `#121212`, `Russo One`, `Barlow`, `Yellowtail` neon eyebrows, diagonal hero & footer `clip-path` cuts, staggered 4-card overlap, `#9b021c` featured card, and angled `#232323` footer) while keeping all updates (bilingual `EN | ಕನ್ನಡ`, `Teacher's Co-operative Society` + `Chikkanayakanahalli, Dist: Tumakuru, PIN: 572214`, `Loan Applications`, and full uncropped Dr. Radhakrishnan hero portrait).
- **2026-12-09 — Implemented Manual Handler Applications, 12-Placeholder Form & Download-Fill-Submit**:
  - Installed `fpdf2==2.9.0` and built `app/pdf_form.py` to auto-generate downloadable Official PDF Application Forms with `Teacher's Co-operative Society, Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214` letterhead, 12+ placeholder boxes, declaration, and 3 signature blocks, plus `/applications/{drive_id}/print-form` (`print_form.html`) for bilingual print/save.
  - Added 12 standard bilingual applicant fields & placeholders (`STANDARD_APPLICANT_FIELDS`) in `app/i18n.py`, enforced minimum 10 fields on Handler drive creation, added Delete drive (`POST /handler/drives/{drive_id}/delete`), and cleared pre-seeded sample drives so only Handler-created applications appear.
  - Added dual-mode submission (`online` 12+ fields OR `manual_upload` of downloaded & filled PDF/JPG/PNG/DOCX) on `/applications/{drive_id}` (`application_detail.html`), tracked in `application_submissions.submission_mode` across `/portal`, `/handler`, and CSV export. Verified end-to-end across EN & KN routes.
- **2026-12-09 — Exposed 12-Placeholder Form & Seeded Initial Loan Application**: Updated `app/templates/application_detail.html` so all 12 placeholders, PDF download, and both online/manual-upload options are visible immediately even before teacher login, and seeded 1 initial `Co-operative Personal & Emergency Teacher Loan` application in `data/society.db` (which Handlers can edit or delete anytime in `/handler`).
- **2026-12-09 — Website-Only Online Application Form**: Per user instruction (*"allow users to fill the application on my website only"*), removed the PDF download / print form / manual upload tabs from `/applications/{id}` (`application_detail.html`), `/handler`, `/portal`, and `app/main.py` so teachers fill and submit the 12-placeholder application directly on the website.
- **2026-12-10 — Mobile/Email Signup & Login, Show Password & Zero-Cost Inbox Password Reset**:
  - Updated `users` schema in `app/db.py` (with automatic migration) so `email` is nullable `UNIQUE` and `mobile` is `UNIQUE`; added `password_resets` and `app_settings` tables.
  - Updated `/register`, `/login`, and `/portal/profile` (`app/main.py`, `app/i18n.py`, `login.html`, `register.html`, `portal.html`) so users can register and sign in using either **Mobile Number** or **Email** (or both).
  - Built zero-cost password recovery (`app/mailer.py` using stdlib `smtplib` + free Gmail App Password / custom SMTP configured in `Handler Desk → Free Email (SMTP)`, with local `data/email_outbox.log` fallback), `/forgot-password`, and `/reset-password` (30-min single-use SHA-256 hashed tokens).
  - Added Show/Hide Password eye-icon toggles (`.password-wrap` + `.toggle-password-btn` in `portal.css` and `app.js`) across `/login`, `/register`, `/reset-password`, and `/handler` SMTP settings.
- **2026-12-10 — Separate Admin Panel (`/admin/*`)**:
  - Built a standalone Admin Console layout (`admin_base.html`, `admin_login.html`, `app/static/css/admin.css`) completely separate from the public website shell, featuring a fixed `268px` sidebar, topbar, mobile drawer, EN/KN language switcher, and theme toggle.
  - Implemented 7 dedicated Admin workspace routes and templates (`/admin/dashboard`, `/admin/applications`, `/admin/submissions`, `/admin/announcements`, `/admin/teachers`, `/admin/inquiries`, `/admin/smtp`) plus `/admin/login` and `/admin/logout`, migrating `/handler` to redirect to `/admin/*`.
  - Added `inquiries.status` (`open` / `resolved`) with automatic schema migration in `app/db.py` and added bilingual `admin_*` UI keys in `app/i18n.py`.
- **2026-12-10 — Removed Demo UI & Upgraded to Live Real-Time Architecture**:
  - Removed all "Demo Credentials" / "Quick Test Accounts" panels and hardcoded password hints from `login.html` and `admin_login.html`; updated `db.py` (`seed_db`) so fresh deployments contain zero fake demo user accounts and redirect `/admin` to first-run Administrator onboarding (`/admin/setup`, `admin_setup.html`).
  - Added `/admin/account` (`admin_account.html`) for updating Administrator email/mobile/password, managing multi-admin access, and purging legacy sample rows, plus Teacher Deletion on `/admin/teachers`.
  - Built real-time Server-Sent Events (`app/realtime.py`, `/api/events/stream`, `/api/live-snapshot`, SQLite `activity_log` table) with live connection indicators, live sidebar/KPI counter sync, activity feed updates, toast alerts in `app.js`, and non-blocking `BackgroundTasks` transactional inbox email notifications (`app/mailer.py`).
- **2026-12-10 — Cleared Seeded Demo Users for Own Admin Creation**:
  - Removed all pre-seeded demo users (`handler@teacherssociety.org`, `teacher@teacherssociety.org`, `ananya.sharma@school.edu`) from `data/society.db` (`users` count = `0`) while preserving the initial Loan Application drive and society circulars.
  - Visiting `/admin` or `/admin/login` now routes directly to `/admin/setup` so the user creates their own Administrator mobile number/email and password.
- **2026-12-10 — Password Reset Diagnostics, Strict Email Validation & Inline Teacher Contact Edit**:
  - Added strict domain validation (`_is_valid_email` requiring `@` + domain dot) across registration and Admin contact editing to prevent typos like `@gmailcom`.
  - Updated `/forgot-password` (`forgot_password.html` & `app/main.py`) to remove stacked default red warning banners, show `.alert-info` styling for Admin SMTP reminders, fix `Nithish`'s `stalliiionn@gmailcom` typo in `data/society.db` to `stalliiionn@gmail.com`, and update Handler Desk wording to Admin Panel.
  - Added inline `Edit Email / Mobile` on `/admin/teachers` and automatic whitespace stripping for Google 16-character App Passwords in `app/mailer.py` and `/admin/smtp/save`.
  - Connected `rahuldixith0007@gmail.com` (`smtp.gmail.com:587`) in `app_settings` and verified live Gmail inbox delivery (`SENT: True DETAIL: Sent via SMTP.`).
  - Bound server to `0.0.0.0:8000` and updated `_resolve_reset_urls` / `send_password_reset_email` in `app/main.py`, `app/mailer.py`, and `admin_smtp.html` so emailed reset links automatically use the PC Wi-Fi LAN IP (`192.168.1.108:8000`) plus `127.0.0.1:8000` fallback so links work when opened in Gmail on a phone on the same Wi-Fi.
- **2026-12-10 — Full Pytest Audit & Security Hardening**:
  - Created isolated `pytest` suite (`pytest.ini`, `tests/conftest.py`, `test_unit_functions.py`, `test_module_integration.py`, `test_auth.py`, `test_blackbox.py`, `test_whitebox.py`, `test_security.py`) covering 25 tests across unit, function, module, block, integration, authentication, black-box, white-box, and security checks.
  - Fixed two findings caught during testing without altering working features: blocked protocol-relative open redirects (`//evil.com`) in `/login` (`app/main.py`) and enforced `_require_admin_dep` via FastAPI `Depends` on admin POST mutations so unauthorized calls immediately return `403` before form validation. Re-ran `pytest`: `25 passed`.
- **2026-12-10 — Added Neon PostgreSQL & Render Deployment Support**:
  - Upgraded `app/db.py` to support both **Neon PostgreSQL** (`DATABASE_URL` via `psycopg[binary]` with `_PgConnWrapper`, `_PgRow`, SQL placeholder translation, and `prepare_threshold=None` for PgBouncer compatibility) and zero-config local SQLite when `DATABASE_URL` is unset.
  - Added DB blob attachment storage (`attachment_data`, `attachment_mime`) in `application_submissions` (`app/db.py` and `app/main.py`) so uploaded documents persist across Render free-tier restarts.
  - Added `render.yaml`, `Procfile`, `.env.example`, `.gitignore`, and `psycopg[binary]>=3.2.0` in `requirements.txt`, plus `tests/test_neon_deploy.py`.
- **2026-12-10 — Pushed Codebase & Decorative README.md to GitHub**:
  - Initialized Git repository, pushed `main` cleanly to `https://github.com/therahuldixit/teachers-cooperative-society.git`, and created decorative `README.md` with badges, Mermaid architecture diagram, workspace matrix, local/Neon+Render deployment instructions, and pytest summary.
- **2026-12-27 — Production-Readiness Verification & Hardening (All 6 Gates)**:
  - **CI & Deployment Protection:** Added `pyproject.toml` (`ruff`), `.github/workflows/ci.yml` (runs `ruff check .` + `pytest -v` in `ci`, and gates `deploy` behind `needs: ci`), and `autoDeploy: false` in `render.yaml`.
  - **Database Pooling & Transactions:** Added bounded pooling (`psycopg_pool.ConnectionPool` for Neon Postgres, `_SqlitePoolGate` semaphore for SQLite, `DatabasePoolExhaustedError` -> HTTP `503`), plus tests for pool exhaustion, 8-worker concurrent HTTP requests, and atomic rollback on failed transactions (`tests/test_production_readiness.py`).
  - **Backup/Restore & Security:** Implemented `GET /admin/backup.json` and `POST /admin/backup/restore` (`export_backup_payload`, `restore_backup_payload` with binary attachment round-trip) guarded by role auth + session-bound HMAC CSRF tokens and same-origin header checks (`app/auth.py`).
  - **External Mailer Resilience:** Upgraded `app/mailer.py` with configurable socket timeouts, exponential backoff retries on transient errors, and `email_deliveries` idempotency duplicate-delivery protection. Verified locally: `ruff check .` passed (`0` errors) and `pytest -v` passed (`37 passed`).
