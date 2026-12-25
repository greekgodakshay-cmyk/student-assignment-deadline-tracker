# Student Assignment & Deadline Tracker

A **100% local, offline**, database-driven academic web application built with Python Flask and SQLite (`sqlite3`) that helps college students manage subjects, assignments, deadlines, subtasks, reference attachments, study focus sessions, workload, recurring tasks, analytics, and printable PDF reports — with **zero external runtime dependencies, no cloud services, and no CDNs**.

## Features

- **Student Accounts & Security:** Registration, login, logout, Werkzeug password hashing, session cookies (`HttpOnly`, `SameSite=Lax`), per-session CSRF verification (form field & `X-CSRFToken` header), strict per-user data isolation, server-side input validation, and parameterized SQLite queries.
- **Subject Management:** Add, edit, and delete subjects with case-insensitive duplicate protection and safe deletion blocking when assignments or recurring rules exist.
- **Assignment Management (A):** Full CRUD with Priority (`Low`, `Medium`, `High`), Status (`Pending`, `In Progress`, `Completed`), automatic overdue detection, estimated completion time (`estimated_minutes`), confirmation dialogs on delete, and dedicated assignment detail page (`/assignments/<id>`).
- **Advanced Search, Filter & Sort (B):** Search titles, descriptions, subject names, and subject codes (with escaped `%`/`_` wildcards); filter by subject, status, priority, deadline window (`overdue`, `today`, `week`, `upcoming`), custom date range (`due_from` / `due_to`), or overdue-only; sort by **urgency score**, due date, priority, status, newest, or oldest.
- **Notification Centre (C):** Header bell icon with live unread badge, lazy-loaded dropdown preview (`/notifications/preview`), automatic overdue / due-today / upcoming deadline alerts with database-level deduplication (`UNIQUE(user_id, dedupe_key)`), and mark-read / mark-all-read controls (`/notifications`).
- **Interactive Monthly Calendar (D):** Sunday-first monthly grid (`/calendar`) with color-coded status indicators (Overdue crimson, In Progress royal gold, Pending neutral, Completed green), Prev/Today/Next navigation, quick add links prefilled with `due_date`, and clickable event pills opening assignment details.
- **Intelligent Task Recommendation (E):** Deterministic, offline priority-scoring algorithm in `services.py` combining deadline proximity, priority weight, estimated workload, and `In Progress` continuity bonus. Shows top recommended tasks with numeric scores and concise human-readable explanations on the Dashboard and Workload view.
- **Progress Analytics (F):** Overall completion rate, pending/in-progress/overdue totals, subject-wise completion bars, priority mix donut chart, and 8-week productivity trend bar chart (`/analytics`) — rendered entirely with local inline SVG.
- **Subtask Checklist (G):** Create, edit, toggle completion, and delete subtasks directly on each assignment detail page with automatic progress bars persisted in SQLite.
- **Local File Attachments (H):** Attach, download, and remove PDFs, images, Office documents, text/markdown/CSV, and ZIP files stored privately outside `static/` (`instance/uploads/`). Validates file extension allowlist and 10 MB size limit, sanitizes display names, stores collision-safe UUID filenames, prevents path traversal, and enforces strict per-user ownership on download/delete.
- **PDF Report Generation (I):** Download overall or subject-wise A4 PDF reports (`/reports/pdf`, `/reports/pdf?subject_id=<id>`) containing student details, summary KPIs, completion progress bar, subject-wise summary, and assignments table. Built with a zero-dependency pure-Python PDF 1.4 generator (`pdf_report.py`).
- **Study Focus Timer (J):** Assignment-linked Pomodoro timer (`/focus`) supporting Focus (25m), Short Break (5m), Long Break (15m), and custom durations (1–120m) with SVG circular progress ring, Start/Pause/Resume/Reset, Web Audio chime, and deduplicated SQLite persistence (`UNIQUE(user_id, client_session_key)`).
- **Workload Analysis (K):** Calculates overdue, weekly, and 14-day daily pending effort (`/workload`), flags overloaded days above a configurable daily hour threshold (default 4h/day) with a local SVG chart, and suggests an ordered completion plan.
- **Recurring Assignments (L):** Create, edit, pause/resume, and delete `daily`, `weekly`, or `monthly` recurring rules (`/recurring`, or optionally from Add Assignment). Handles month-end clamping (e.g., Jan 31 → Feb 28/29) and prevents duplicate generation via `UNIQUE INDEX` on `(recurring_rule_id, due_date)`.
- **Activity History (M):** Timestamped, user-scoped audit log (`/activity` + dashboard recent activity feed) recording assignment, subject, subtask, attachment, focus, and recurring events with category filters.
- **Theme & Branding:** Preserves the black-white-royal-gold theme, radar logo, subtle repeating background texture, animations, and System / Light / Dark switcher across every page.

## Technology Stack

- **Backend:** Python 3.11, Flask 3.1.3, python-dotenv 1.2.4 *(no additional runtime packages required)*
- **Database:** SQLite via built-in `sqlite3` (`instance/assignments.db`) with safe idempotent schema migrations
- **Frontend:** HTML5 (Jinja2), hand-written CSS3 (CSS variables for Light/Dark/System themes), Vanilla JavaScript, local inline SVG charts
- **PDF Export:** Zero-dependency pure-Python PDF 1.4 writer (`pdf_report.py`)
- **Testing:** pytest 9.2.0

## Project Structure

```text
Student_Assignment_Tracker/
├── app.py                   # Flask app factory, routes, auth, CSRF, error handlers
├── config.py                # Env config, upload rules, size limits, cookie flags
├── database.py              # SQLite connection helper, PRAGMA foreign_keys, idempotent migrations
├── services.py              # Scoring, notifications, recurring sync, calendar, analytics, workload
├── pdf_report.py            # Zero-dependency pure-Python PDF 1.4 report generator
├── schema.sql               # Full SQLite schema (all 9 tables + indexes)
├── seed_demo.py             # Idempotent script to populate demo data
├── requirements.txt         # Pinned runtime dependencies (Flask, python-dotenv)
├── requirements-dev.txt     # Runtime + pytest
├── .env.example             # Sample environment configuration
├── .gitignore               # Excludes .venv, .env, caches, *.db, and instance/uploads/
├── instance/
│   ├── .gitkeep
│   ├── assignments.db       # Local SQLite database (auto-created/migrated on startup)
│   └── uploads/             # Private local attachment storage (gitignored)
├── templates/               # 18 Jinja2 HTML templates (all extending base.html)
├── static/
│   ├── css/style.css        # Responsive black-white-royal-gold stylesheet
│   ├── js/script.js         # Validation, theme toggle, dropdowns, Pomodoro timer, activity loader
│   └── images/
└── tests/                   # 35 automated pytest checks (auth, subjects, assignments, security, upgrades)
```

## Database Migrations & Data Preservation

On startup, `database.init_db(app)`:
1. Runs `schema.sql` (`CREATE TABLE IF NOT EXISTS` for all new tables: `subtasks`, `attachments`, `notifications`, `focus_sessions`, `recurring_rules`, `activity_logs`).
2. Calls `migrate_db(conn)` to inspect `PRAGMA table_info(assignments)` and safely add `estimated_minutes`, `completed_at`, and `recurring_rule_id` only if missing.
3. Backfills `completed_at` for previously completed assignments so weekly productivity trends remain accurate.
4. Creates the partial unique index `idx_assignments_recurring_due` to prevent duplicate recurring assignments.

All existing user, subject, and assignment rows are preserved intact across restarts and upgrades.

## Setup & Local Execution (Windows PowerShell)

```powershell
cd "C:\Users\Akshay aravind .rv\OneDrive\Documents\Student_Assignment_Tracker"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Open in your local browser:

```text
http://127.0.0.1:5000
```

Optional demo data (`demo@example.com` / `Demo@12345`):

```powershell
python seed_demo.py
```

Run automated tests (uses isolated temporary databases and upload folders):

```powershell
python -m pytest tests/ -v
```
