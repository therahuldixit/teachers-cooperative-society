<div align="center">

<img src="app/static/images/crest.svg" alt="Teacher's Co-operative Society Crest" width="88" />

# 🏫 Teacher's Co-operative Society
### ✨ **Tq : Chikkanayakanahalli · Dist : Tumakuru · PIN : 572214** ✨

**Bilingual (`English | ಕನ್ನಡ`) Digital Member Portal, Online Loan & Welfare Applications, Live SSE Notifications & Separate Admin Console**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/Neon-PostgreSQL-00E599?style=for-the-badge&logo=postgresql&logoColor=black)](https://neon.tech/)
[![SQLite](https://img.shields.io/badge/SQLite-Local%20Dev-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Render](https://img.shields.io/badge/Deploy-Render-46E3B7?style=for-the-badge&logo=render&logoColor=black)](https://render.yaml)
[![Pytest](https://img.shields.io/badge/Tests-30%20Passed-22C55E?style=for-the-badge&logo=pytest&logoColor=white)](tests/)

</div>

---

## 🌟 Overview

**Teacher's Co-operative Society** is a dedicated, paperless web platform built exclusively for **school teachers** in **Chikkanayakanahalli Taluk, Tumakuru District (PIN 572214)**. It brings together society scheme releases, 12-field online loan & welfare applications, official circulars, member verification, and live real-time status updates in both **English** and **ಕನ್ನಡ (Kannada)**.

Honoring **Dr. Sarvepalli Radhakrishnan** with a high-contrast dark (`#121212`) & crimson (`#fa2044`) visual identity (plus instant Moon/Sun Light-Dark theme switching), the platform separates the **Public Teacher Portal** from a dedicated **Admin Console (`/admin/*`)**.

---

## 🚀 Key Features

### 👩‍🏫 For School Teachers & Visitors
- 🌐 **Full Bilingual Switching (`EN | ಕನ್ನಡ`)** — Seamless language toggle across navigation, hero sections, forms, status badges, placeholders, and announcements (`app/i18n.py` + `Noto Sans Kannada`).
- 📝 **12-Placeholder Online Applications (`/applications`)** — Teachers apply directly on the website for Loans, Welfare Grants, Membership IDs, and Seminars using a structured 12+ field form with optional supporting document uploads (`.pdf`, `.png`, `.jpg`, `.docx` up to 5 MB).
- 📱 **Mobile Number or Email Auth (`/register`, `/login`)** — Register and sign in seamlessly using a 10-digit mobile number (auto-normalizing `+91` / `0` prefixes), an email address, or both, with 👁️ **Show/Hide Password** eye toggles.
- 🔐 **Zero-Cost Gmail Inbox Password Recovery (`/forgot-password`, `/reset-password`)** — 30-minute single-use SHA-256 hashed reset tokens sent directly via `smtplib` + Google App Password (auto-resolves LAN / `APP_BASE_URL` links for mobile + desktop).
- 📊 **Personal Teacher Portal (`/portal`)** — Track live submission reference codes (`TCS-2026-XXXX`), Admin review decisions (`SUBMITTED`, `UNDER REVIEW`, `APPROVED`, `NEEDS INFO`, `REJECTED`), remarks, and verified membership badge.
- 📢 **Pinned Circulars & Notice Board (`/announcements`)** — Searchable & category-filtered official notices (`URGENT`, `CIRCULAR`, `EVENT`, `NOTICE`).

### 🛡️ Separate Admin Console (`/admin/*`)
- 🔒 **First-Run Onboarding (`/admin/setup`)** — On fresh databases with zero users, `/admin` locks into an initial Administrator creation screen (zero hardcoded demo credentials).
- ⚡ **Real-Time Live Console (`/api/events/stream`, `/api/live-snapshot`)** — Server-Sent Events (SSE) push live green **LIVE** toast notifications, update sidebar & KPI counts instantaneously without page reload, and append to the **Live Activity Feed** (`activity_log`).
- 🛠️ **7 Dedicated Admin Workspaces:**
  | Workspace | Route | Capabilities |
  | :--- | :--- | :--- |
  | 📊 **Dashboard Overview** | `/admin/dashboard` | Live KPI counters, pending teacher queue, recent submissions & live activity feed |
  | 📂 **Manage Applications** | `/admin/applications` | Create schemes (`>=10` custom placeholders), feature on Home spotlight, Open/Close, Delete |
  | 📥 **Review Submissions** | `/admin/submissions` | Filter by drive/status/keyword, save review decisions + notes, export CSV (`/export`) |
  | 📣 **Announcements** | `/admin/announcements` | Publish notices, pin/unpin urgent banners, delete circulars |
  | ✅ **Teacher Directory** | `/admin/teachers` | Search/filter teachers, verify/revoke accounts, inline edit email/mobile, delete |
  | 💬 **Helpdesk Inquiries** | `/admin/inquiries` | Review `/contact` messages, toggle `OPEN ↔ RESOLVED`, delete |
  | 📧 **Email & SMTP Setup** | `/admin/smtp` | Configure Gmail App Password SMTP, set `APP_BASE_URL`, test inbox delivery, inspect outbox |
  | 🔑 **Account & Security** | `/admin/account` | Update Admin email/mobile/password, add/remove co-administrators |

---

## 🏗️ Architecture

```mermaid
flowchart LR
    T["👩‍🏫 Teacher / Visitor Browser<br/>(EN / ಕನ್ನಡ · Dark / Light)"] -->|HTTP & SSE| APP["⚡ FastAPI + Jinja2<br/>(app/main.py)"]
    A["🛡️ Admin Browser<br/>(/admin/* Sidebar Console)"] -->|HTTP & SSE| APP
    APP -->|SSE Broadcast| RT["📡 Realtime Bus<br/>(app/realtime.py)"]
    APP -->|HMAC Cookies & Scrypt| AUTH["🔐 Auth & Tokens<br/>(app/auth.py)"]
    APP -->|BackgroundTasks| MAIL["📧 Gmail SMTP<br/>(app/mailer.py)"]
    APP -->|DATABASE_URL unset| SQLITE[("🗄️ SQLite<br/>data/society.db")]
    APP -->|DATABASE_URL set| NEON[("🐘 Neon PostgreSQL<br/>BYTEA Uploads & Tables")]
```

---

## 📁 Project Structure

```text
├── app/
│   ├── main.py              # FastAPI routes, SSE stream, teacher & separate /admin/* controllers
│   ├── db.py                # Dual SQLite + Neon PostgreSQL adapter, migrations & initial drive seed
│   ├── auth.py              # Scrypt password hashing & HMAC-signed HttpOnly session cookies
│   ├── i18n.py              # Bilingual English & Kannada dictionary + 12 standard form placeholders
│   ├── mailer.py            # Free Gmail/SMTP transactional alerts & password reset emails
│   ├── realtime.py          # asyncio SSE event broadcaster & SQLite/Postgres activity_log writer
│   ├── static/
│   │   ├── css/             # portal.css, admin.css, local.css, dark.css, grid.css, root.css
│   │   ├── images/          # crest.svg, hero-bg.jpg (Dr. Radhakrishnan), theme icons & showcases
│   │   └── js/app.js        # Theme persistence, password eye toggles & EventSource SSE client
│   └── templates/           # Jinja2 templates for public pages, portal, and 9 standalone admin views
├── tests/                   # 30 isolated pytest checks (unit, auth, white/black-box, security, Neon)
├── requirements.txt         # FastAPI, Uvicorn, Jinja2, python-multipart, fpdf2, psycopg[binary]
├── render.yaml              # Render Blueprint configuration
├── Procfile                 # Single-worker Uvicorn launch command for SSE consistency
├── pytest.ini               # Pytest configuration
└── .env.example             # Sample environment variables for Neon Postgres, Render & SMTP
```

---

## 💻 Local Quick Start

1. **Create & activate a virtual environment, then install dependencies:**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Start the FastAPI server:**
   ```bash
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

3. **Initialize your Administrator account:**
   - Open `http://127.0.0.1:8000/admin` — you will be guided automatically to `/admin/setup` to create your primary Admin credentials.
   - Public site & Teacher Portal: `http://127.0.0.1:8000/`

---

## ☁️ Deploying Online (Neon + Render)

This repository is pre-configured for **Render** (`render.yaml`, `Procfile`) and **Neon Serverless PostgreSQL** (`psycopg[binary]`), with uploaded documents stored directly in `BYTEA` columns so free-tier dyno restarts never lose files.

1. **Create a PostgreSQL Database on [Neon](https://neon.tech):**
   - Copy your **Pooled Connection String** (`postgresql://...?sslmode=require`).
2. **Deploy on [Render](https://render.com):**
   - Create a **Web Service** (or **Blueprint** from `render.yaml`) linked to this repo (`uvicorn app.main:app --host 0.0.0.0 --port $PORT`).
   - Add the Environment Variables shown in [`.env.example`](file:///e:/Society%20Web/.env.example):
     - `DATABASE_URL` — Neon pooled Postgres URI
     - `APP_BASE_URL` — Your deployed Render HTTPS URL (for Gmail reset links)
     - `SOCIETY_SECRET` — Long random secret string (auto-generated by `render.yaml`)
     - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` *(optional — can also be configured inside `/admin/smtp`)*
3. Open `https://<your-render-url>/admin` once live to complete `/admin/setup`.

---

## 🧪 Running Tests

All **30 automated tests** run against isolated temporary databases (`tmp_path`) without touching local `data/society.db`:

```bash
pytest -v
```

| Test Module | Coverage | Count |
| :--- | :--- | :---: |
| `tests/test_unit_functions.py` | Helpers, scrypt hashing, session tokens, LAN URL resolution, EN/KN key parity | 7 |
| `tests/test_module_integration.py` | Mailer outbox, SSE event bus, full Admin ↔ Teacher ↔ Helpdesk lifecycle | 3 |
| `tests/test_auth.py` | Mobile/email signup, single-use reset tokens, unverified gate, role isolation | 3 |
| `tests/test_blackbox.py` | HTTP status codes, static assets, EN/KN switching, 404s, `/api/live-snapshot` | 3 |
| `tests/test_whitebox.py` | DB hash invariants, `>=10` field gate, FK nullification, upload/duplicate checks | 4 |
| `tests/test_security.py` | XSS escaping, open redirect blocking, SQLi safety, IDOR, cookie flags | 5 |
| `tests/test_neon_deploy.py` | Postgres SQL translation, `_PgRow`, `RETURNING id`, ephemeral-disk upload survival | 5 |

---

<div align="center">

Built with ❤️ for **Teacher's Co-operative Society — Chikkanayakanahalli, Tumakuru**

</div>
