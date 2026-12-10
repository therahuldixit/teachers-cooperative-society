# Project Plan: School Teachers Society Web Application

## 1. Vision & Core Purpose
Build a dedicated, full-stack web application for a **School Teachers Society** where:
- **Society Handlers (Admins)** can release, configure, and manage official applications/schemes (welfare grants, professional fellowships, medical relief, digital ID cards, housing/education loans, seminar registrations) and publish/pin society announcements, circulars, and urgent notices.
- **School Teachers (Members)** can register and verify their school-teacher status, browse all released applications, submit applications online with supporting details/documents, track real-time review status, and stay informed via the society's Announcements & Circulars hub.
- **Visual Identity & Architecture**: Faithfully mirrors the exact aesthetic, typography, color system, dark/light mode mechanics, diagonal geometry, neon flicker accents, and section architecture of `https://www.westsideelectricalnw.com/`.

---

## 2. Exact Design System & Visual Fidelity (`westsideelectricalnw.com` Blueprint)

Every visual token and layout pattern from `https://www.westsideelectricalnw.com/` is preserved and adapted cleanly for **Teacher's Co-operative Society (Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214)**:

### A. Color Palette
| Token | Hex / Value | Usage |
|---|---|---|
| `--primary` | `#fa2044` | Crimson red accent: CTAs, active borders, card glow, highlight text, triangle accents, scrollbar thumb |
| `--primaryDark` | `#9b021c` | Deep crimson: dark-mode toggle fill, featured center card background, portfolio grid backing |
| `--dark` | `#121212` | Dark-mode primary page background (default theme) |
| `--medium` | `#292929` | Light-mode primary ink, button hover state |
| `--light` | `#3c3c3c` | Elevated dark surfaces & subtle dividers |
| Card Dark Surface | `#181616` | Dark-mode cards with `1px solid #fa2044`, `4px` bottom `#fa2044` border, and crimson glow |
| Footer Surface | `#232323` | Angled dark footer surface across both light and dark modes |

### B. Typography
- **Display Headings (`h1`, `h2`)**: `Russo One`
- **Body & UI Copy**: `Barlow` & `Roboto` (plus `Noto Sans Kannada` for Kannada mode)
- **Dark-Mode Neon Eyebrows (`.neon`)**: `Yellowtail` cursive script with `neonGlow` flicker animation.

---

## 3. Page & Route Architecture

### Public & Society Showcase Routes (Exact Reference Design)
- **`/` (Home)**:
  1. Hero (`#hero`) — "Empowering School Teachers Across Every Campus" + primary CTAs (`Apply Now` / `View Announcements`)
  2. 4 Staggered Pillars (`#cards`) — *Welfare Grants*, *Digital Member ID*, *Official Circulars*, *Teacher Support*
  3. About the Society (`#about`) — Mission, 100% digital paperless society workflow, eligibility (dedicated exclusively to school teachers)
  4. Active Application Drives (`#services`) — Top 3 featured open applications (center card highlighting the priority/urgent scheme) + link to full Applications directory
  5. Community & Campus Showcase (`#portfolio`) — Bento grid of teacher conventions, award ceremonies, workshops, and school outreach
  6. Latest Announcements & Member Voices (`#reviews`) — Live 2×2 grid pulling latest pinned announcements/circulars + teacher testimonials
  7. Society Leadership Note (`#quality`) — Message & signature from the Society President / Secretary
- **`/about`**: Detailed society charter, committee office bearers, eligibility rules, and FAQ accordion (`faq.js`-style interactive toggles).
- **`/announcements`**: Full Announcements & Circulars Hub — filter by category (`Urgent`, `Circular`, `Event`, `Welfare`), search by keyword, pinned notices at top, click-through to full notice/circular view (`/announcements/[id]`).
- **`/applications`**: Full catalog of Society Applications & Schemes — filter by status (`Open`, `Closing Soon`, `Closed`) and category (`Financial Welfare`, `Academic & Training`, `Membership & ID`, `Events`), showing deadlines, eligibility summary, and direct `Apply` button.
- **`/applications/[id]`**: Scheme details + dynamic **Online Application Form** (auto-fills verified teacher profile fields, renders scheme-specific questions, supports document/proof attachment upload, validates deadline & duplicate-submission rules, generates a confirmation receipt ID).
- **`/contact`**: Society Helpdesk inquiry form, office contact details, regional chapter zones, and paperless support information.

### Authenticated Portals (Same `#121212` / `#fa2044` / `Russo One` + `Barlow` Design Language)
- **`/login` & `/register`**:
  - Role-aware authentication:
    - **School Teacher Registration**: Full Name, Email, Password, School Name, School District/Zone, Teacher Employee/Registration Code, Teaching Level/Subject, Years of Service.
    - **Handler (Admin) Login**: Dedicated handler account(s) seeded & managed securely.
- **`/portal` (Teacher Member Portal)**:
  - Summary KPI strip (Active Applications, Pending Reviews, Approved Grants/IDs, Unread Urgent Notices).
  - **My Applications** table/cards with live status badges (`Submitted`, `Under Review`, `Approved`, `Needs Info`, `Rejected`), submission timestamps, attached file links, and handler review remarks.
  - **Teacher Verification Status** badge (`Verified School Teacher` / `Pending Verification`) and editable profile.
  - **Announcements Feed** tailored to teachers.
- **`/handler` (Society Handler / Admin Control Panel)**:
  - **Manage Applications & Schemes**: Create new application drives (title, category, summary, eligibility, deadline, open/closed toggle, custom dynamic form fields JSON/builder), edit existing drives, or close expired drives.
  - **Review Teacher Submissions**: Filter submissions by drive or status, inspect teacher details & uploaded documents, update status (`Under Review`, `Approved`, `Needs Info`, `Rejected`), write official handler remarks, and export submissions to CSV.
  - **Publish & Manage Announcements**: Create, edit, pin/unpin, or archive announcements/circulars (`Urgent`, `Notice`, `Circular`, `Event`) that immediately update `/` and `/announcements`.
  - **Teacher Directory & Verification**: Approve/verify newly registered teachers so only legitimate school teachers access member-only applications.

---

## 4. Technical Architecture & Stack (Approved: Python FastAPI Monolith)

- **Backend & Server**: **Python 3.14 + FastAPI + Uvicorn** — single deployable Python web application serving server-rendered Jinja2 HTML templates, REST/form endpoints, static assets, and file uploads (no separate React build or split frontend/backend server required).
- **Templates & Styling**: **Jinja2** templates + custom CSS architecture mirroring `westsideelectricalnw.com` (`root.css`, `dark.css`, `animations.css`, `local.css`, `grid.css`, plus `portal.css`), loading `Russo One`, `Barlow`, `Roboto`, and `Yellowtail` from Google Fonts.
- **Hero Background**: Uses the user-uploaded portrait (`app/static/images/hero-bg.jpg`) behind `#hero` with the signature `70%` dark scrim and dual diagonal `clip-path` cuts (`white-clip` + `red-clip`).
- **Database**: Python built-in **`sqlite3`** stored locally at `data/society.db`, with automatic idempotent schema initialization and realistic seed data.
  - Core tables:
    1. `users` (`id`, `name`, `email`, `password_hash`, `role` [`teacher` | `handler`], `school_name`, `teacher_code`, `district`, `subject_grade`, `years_experience`, `is_verified`, `created_at`)
    2. `application_drives` (`id`, `slug`, `title`, `category`, `summary`, `eligibility`, `deadline`, `status` [`open` | `closed`], `is_featured`, `form_fields_json`, `created_by`, `created_at`)
    3. `application_submissions` (`id`, `reference_code`, `drive_id`, `teacher_id`, `form_data_json`, `attachment_path`, `status` [`submitted` | `under_review` | `approved` | `needs_info` | `rejected`], `handler_notes`, `reviewed_by`, `created_at`, `updated_at`)
    4. `announcements` (`id`, `title`, `category` [`urgent` | `circular` | `event` | `notice`], `summary`, `content`, `is_pinned`, `published_at`, `author_id`)
    5. `inquiries` (`id`, `name`, `email`, `school_name`, `subject`, `message`, `created_at`)
- **Authentication & Security**:
  - `hashlib.scrypt` password hashing + HMAC-SHA256 signed HTTP-only session cookies.
  - Server-side role dependencies enforcing `handler` privileges for releasing applications, reviewing submissions, verifying teachers, and publishing announcements, and `teacher` privileges for applying and tracking submissions.
- **File Uploads**: Local upload handling storing teacher supporting documents safely inside `uploads/` with filename sanitization and type/size validation (PDF, PNG, JPG).

---

## 5. Implementation Phases

1. **Phase 1 — FastAPI Setup & Exact Design System**:
   - Initialize Python 3.14 virtual environment via `uv`, install `fastapi`, `uvicorn`, `jinja2`, `python-multipart`.
   - Copy user-uploaded portrait to `app/static/images/hero-bg.jpg` and build custom SVG icons, triangle meshes, and `westsideelectricalnw.com`-matched CSS (`root.css`, `dark.css`, `animations.css`, `local.css`, `grid.css`, `portal.css`) + dark/light toggle JS.
2. **Phase 2 — SQLite Schema, Seed Data & Auth**:
   - Implement `app/db.py` (`sqlite3`) with tables, seed data (active teacher schemes, announcements, demo Teacher & Handler accounts), and `app/auth.py` (`scrypt` + HMAC cookie sessions).
3. **Phase 3 — Reference-Matched Public Pages**:
   - Build `/` (all 7 sections matching `westsideelectricalnw.com` layout and geometry with the uploaded portrait hero background), `/about`, and `/contact` (wired to SQLite `inquiries`).
4. **Phase 4 — Teacher Applications & Portal**:
   - Build `/applications`, `/applications/{id}` (dynamic form + file upload), and `/portal` (status tracking, handler remarks, verified badge).
5. **Phase 5 — Announcements & Circulars Hub**:
   - Build `/announcements` and `/announcements/{id}` with pinned urgent alert banner and category filters.
6. **Phase 6 — Society Handler (Admin) Control Panel**:
   - Build `/handler` with management tabs for: *Release/Manage Applications*, *Review Submissions & CSV Export*, *Publish/Pin Announcements*, and *Verify School Teachers*.
7. **Phase 7 — Verification & Polish**:
   - Run FastAPI server, test all routes, auth flows, submissions, uploads, handler actions, announcements, and dark/light modes.

---

## 6. Approved Revision Plan: Manual Handler Applications, 12-Placeholder Form & Download-Fill-Submit

### A. Clean Slate & Manual-Only Handler Creation (`/handler`)
- Clear all pre-seeded sample application drives and sample submissions from `data/society.db` and `seed_db()`, so **only applications manually created by the Society Handler appear** (keeping user accounts and announcements intact).
- Add a **Delete Application Drive** action (`POST /handler/drives/{drive_id}/delete`) alongside **Close / Reopen** (`toggle`) in `/handler`.
- Upgrade **Release New Application / Scheme** in `/handler`:
  - Pre-populated with a **12-field Teacher's Co-operative Society Standard Form** (enforcing **minimum 10 fields with descriptive placeholders**) using a simple `Field Label | Placeholder Hint | Type` line format that Handlers can edit, extend, or customize per application.
  - When no applications exist yet, `/` and `/applications` show a clean notice prompting teachers to check back after Handlers release a drive.

### B. Standard 12+ Applicant Fields & Placeholders (Bilingual EN & KN)
Every application form includes at least **12 structured fields with realistic placeholders** (plus any extra fields added by the Handler):
1. **Applicant Full Name** (`e.g., Ramesh B. N.`)
2. **KGID / Teacher Employee ID** (`e.g., KGID-1482930`)
3. **Society Membership Number** (`e.g., TCS-CNH-0412`)
4. **School Name & Village/Town** (`e.g., Govt. High School, Huliyar, Chikkanayakanahalli`)
5. **Designation & Subject Taught** (`e.g., Assistant Master (TGT) — Mathematics`)
6. **Date of Joining & Years of Service** (`e.g., 12/06/2014 (12 Years)`)
7. **Mobile Number (WhatsApp / SMS)** (`e.g., +91 98450 12345`)
8. **Residential Address with PIN Code** (`e.g., Ward 4, Chikkanayakanahalli, Tumakuru - 572214`)
9. **Monthly Gross & Net Salary (Rs.)** (`e.g., Gross: Rs. 62,500 / Net: Rs. 51,200`)
10. **Requested Loan / Benefit Amount (Rs.) & Tenure** (`e.g., Rs. 2,00,000 for 36 Months`)
11. **Purpose / Statement of Application** (`e.g., House renovation / Higher education expenses`)
12. **Surety / Guarantor Teacher Name & KGID** (`e.g., Smt. Lakshmi Devi — KGID-1920411`)

### C. Auto-Generated Printable & Downloadable Official Form
- **`GET /applications/{drive_id}/download-form`**: Auto-generates and streams a downloadable `.pdf` official application form (using `fpdf2`) built directly from the drive's 12+ fields & placeholders, complete with `Teacher's Co-operative Society, Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214` header, eligibility summary, fill-in boxes showing placeholder hints, declaration, and Applicant + Surety + Headmaster signature blocks.
- **`GET /applications/{drive_id}/print-form`**: Companion bilingual (English & Kannada) print-ready Official Form page (`Save as PDF` / direct print).

### D. Dual-Mode Submission Workflow (`/applications/{drive_id}`)
Teachers can choose either submission mode on the application page:
1. **Option 1 — Fill Online (12+ Placeholder Fields)**: Complete all placeholder fields directly on the website (+ optional supporting attachment) and submit.
2. **Option 2 — Download, Fill Manually & Upload**: Download the Official Form, fill it manually by hand or PDF, and upload the completed scan/file (`PDF`, `JPG`, `PNG`, `DOCX`) with quick confirmation to submit.
- Both modes store `submission_mode` (`online` vs `manual_upload`), generate a Reference ID (`TCS-2026-XXXX`), display in `/portal`, and appear in `/handler` for review, download, approval, and remarks.

---

## 7. Ready for Implementation Approval
Once you confirm this finalized plan, I will implement all database, PDF generation, template, and bilingual updates and verify every flow.
