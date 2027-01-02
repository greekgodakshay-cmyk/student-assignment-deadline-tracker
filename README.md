# Student Assignment & Deadline Tracker — V3.0 Flagship Enterprise

**Enterprise Institutional Academic Management Platform** (100% Local & Offline-Ready)

Built with **Python 3.11**, **Flask 3.1**, **SQLite (WAL Mode)**, **Waitress WSGI**, **Argon2id (`argon2-cffi`)**, **Jinja2**, **HTML5/CSS3**, and vanilla **JavaScript**.

---

## Key Features

### Dual-Role Platform (Single Login Page)
- **Mentor / Administrator Portal (`/admin`)**:
  - 10 clickable KPI summary cards + animated completion ring
  - Student directory (search, branch/semester/section/subject/completion filters, sorting, pagination, profile view, disable/reactivate, private academic messaging)
  - Official institutional subject management & bulk enrollment
  - Teacher-created assignments (Draft/Publish, optional reference material, deadline extension in **IST**, duplicate, archive, CSV export)
  - Submission review queue (download, marks, feedback, return for revision)
  - Targeted announcements, institutional analytics, audit log, mentor profile, and safe legacy record converter
  - **Command Palette (`Ctrl+K`) & Keyboard Shortcuts (`?`)**: instant role-scoped live search & navigation (100% offline vanilla JS)
  - **Mentor Gradebook Matrix (`/admin/gradebook`)**: Students × Assignments grid, Indian 10-point CGPA & letter grades, column averages, formula-safe CSV export
  - **Offline Integrity & Similarity Check (`/admin/assignments/<id>/similarity`)**: exact SHA-256 duplicate detection + 5-word shingle Jaccard overlap for TXT & DOCX
  - **Student Official Transcript (`/my-transcript`) & Coursework Kanban Board (`/my-assignments/board`)**: printable CGPA transcript, real-data achievement badges, and 4-column workflow board
  - **Institutional Settings (`/admin/settings`)**: branding, grading pass threshold, late grace window, and site-wide notice banner
  - **System Health & Backup Console (`/admin/system`)**: live DB integrity check, WAL status, runtime request/latency/status metrics, security posture checklist, and one-click verified SQLite hot backups (`sqlite3.backup()`)
  - **Weighted Grading Rubrics**, **Assignment Q&A** (public + private threads), **Extension Request Queue** (per-student custom deadline overrides), **Two-Way Messaging Inbox (`/admin/messages`)**, and **At-Risk Early Warning Radar**
  - **Read-Only API v1**: `/api/v1/student/summary` & `/api/v1/admin/overview` (strictly RBAC-scoped) + student **GDPR JSON data export** (`/profile/export-data`)
  - **Personal Budget Savings Goals, Recurring Monthly Bills & 6-Month Cashflow Trend** (exact integer paise ₹, idempotent logging, student-only)
  - **Bulk Student CSV Import/Export**, **Audit Log Pro** (search/filter/pagination/CSV export), **Submissions Queue Pro** (search/subject filter/CSV export/bulk evaluation), and **Assignment Grading & Timeliness Analytics** (mean/median/min/max/σ & distribution histogram)
  - **Liveness/Readiness Probes**: `/healthz` and `/readyz` JSON endpoints + `X-Request-ID` correlation & `X-Response-Time-Ms` headers
- **Student Experience (`/dashboard`, `/my-assignments`, `/my-subjects`)**:
  - Preserved V1.0 personal workspace + Academic Radar + Focus Timer + Calendar + PDF Report
  - Official enrolled subjects & teacher assignments with IST countdowns and offline **`.ics` calendar export**
  - Drag-and-drop versioned document uploads (**PDF, DOCX, TXT, PPTX, XLSX** up to 20 MB; magic-byte, zip-bomb & OOXML container validation blocking executables and macros)
  - Printable/verifiable **Official Submission Receipts** (`/submissions/<id>/receipt`) with SHA-256 document checksums
  - Marks, mentor feedback, announcements, direct messages, profile completion, and official academic analytics
- **Discreet Student Personal Budget (`/budget`)**:
  - Subtle wallet icon in top bar (`Personal Budget`)
  - Exact **integer paise** arithmetic in Indian Rupees (`₹`)
  - Monthly budgets, income/expense tracking, category breakdown, daily spending allowance, overspending alert, month history, and formula-safe CSV export
  - **Strictly private**: `@student_required` — Mentor/Admin receives `403 Forbidden`

### Security & Traffic Resilience
- **Password Hashing**: Memory-hard **Argon2id** (`64 MiB`) with transparent upgrade-on-login from legacy Werkzeug `scrypt` hashes.
- **Session Hardening**: Session rotation on login, `session_version` instant revocation, idle timeout (60 min), absolute timeout (12 h), soft User-Agent binding, `HttpOnly`, `SameSite=Lax`, CSRF tokens, brute-force lockout (5 attempts → 15 min).
- **Email Policy**: Offline RFC validation (`email-validator`, `check_deliverability=False`) rejecting `.in`, `.gov`, `.gov.in`, `.ac.in`, `.co.in` on new registrations/changes while allowing `@inside.com`, `@gmail.com`, `@university.edu`, etc. Existing accounts grandfathered.
- **Traffic Resilience**: SQLite **WAL mode** + `busy_timeout=10000`, thread-safe sliding-window rate limiter (`429`), and **Waitress WSGI** (`16` threads, `200` connection limit, debug off).
- **HTTP Headers**: `CSP`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Cross-Origin-Opener-Policy`, `Permissions-Policy`, `Cache-Control: no-store`.

---

## Quick Start (Windows)

### Option 1: Double-click launcher
```bat
START.bat
```
Starts the multi-threaded **Waitress WSGI** server (`serve.py`) at `http://127.0.0.1:5000` and opens your browser. Run `STOP.bat` to shut it down.

### Option 2: Command line
```powershell
.venv\Scripts\python.exe serve.py
```

### Run Automated Tests
```powershell
.venv\Scripts\python.exe -m pytest tests -v
```

---

## Documentation
- [TEST_REPORT.md](TEST_REPORT.md) — Actual verification & test results (80/80 passing)
- [CHANGELOG.md](CHANGELOG.md) — Full V1.0 → V2.0 change log
- [VIVA_GUIDE.md](VIVA_GUIDE.md) — Examiner-ready architecture & viva Q&A
- [docs/DATABASE_MIGRATION.md](docs/DATABASE_MIGRATION.md) — Safe migration details & backup location
