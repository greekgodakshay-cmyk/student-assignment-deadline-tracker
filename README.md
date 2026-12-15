# Student Assignment & Deadline Tracker

A local, offline, database-driven web application built with Python Flask and SQLite (`sqlite3`) that helps college students manage academic subjects, track assignments, monitor priorities and statuses, and spot upcoming or overdue deadlines.

## Features

- **Student Accounts:** Registration, login, logout, Werkzeug password hashing, and session-based authentication.
- **Subject Management:** Add, edit, and delete subjects with duplicate-name protection and safe deletion blocking when assignments exist.
- **Assignment Management:** Create, edit, delete, and quickly update assignment status (`Pending`, `In Progress`, `Completed`) with priority levels (`Low`, `Medium`, `High`) and descriptions.
- **Dashboard:** Displays counts for Total, Pending, In Progress, Completed, and Overdue assignments, plus overdue alerts and the next 5 assignments due within 7 days.
- **Search, Filter & Sort:** Search titles and descriptions (with escaped `%` and `_` wildcards), filter by subject, status, priority, or overdue-only, and sort by due date, priority, status, or newest added.
- **Deadline Overview:** Dedicated `/deadlines` page separating overdue items (with days overdue) and upcoming items (with days remaining).
- **Security:** Per-session CSRF protection on all POST requests, server-side input validation, strict per-user ownership checks, parameterized SQLite queries, and `HttpOnly` / `SameSite=Lax` session cookies.

## Technology Stack

- **Backend:** Python 3.11, Flask 3.1.3, python-dotenv 1.2.4
- **Database:** SQLite via Python built-in `sqlite3` (stored locally in `instance/assignments.db`; no separate database server needed)
- **Frontend:** HTML5 (Jinja2 templates), hand-written CSS3 (system fonts, no CDNs), Vanilla JavaScript
- **Testing:** pytest 9.2.0

## Project Structure

```text
Student_Assignment_Tracker/
├── app.py                   # Flask app factory, routes, auth, CSRF, validation
├── config.py                # Environment configuration (.env loading, cookie settings)
├── database.py              # SQLite connection helper, PRAGMA foreign_keys, init_db
├── schema.sql               # SQLite schema (users, subjects, assignments, indexes)
├── seed_demo.py             # Idempotent script to populate demo data
├── requirements.txt         # Pinned runtime dependencies
├── requirements-dev.txt     # Runtime + pytest test dependency
├── .env.example             # Sample environment configuration
├── .gitignore               # Excludes .venv, .env, caches, and *.db files
├── instance/
│   ├── .gitkeep
│   └── assignments.db       # Local SQLite database (auto-created on startup)
├── templates/               # Jinja2 HTML templates (10 files)
├── static/
│   ├── css/style.css        # Responsive academic stylesheet
│   ├── js/script.js         # Client-side validation, delete confirmations, flash auto-dismiss
│   └── images/
├── tests/                   # Pytest suite (auth, subjects, assignments, security)
└── docs/
    ├── SRS.md               # Software Requirements Specification
    ├── TEST_REPORT.md       # Automated and manual verification report
    ├── STARUML_GUIDE.md     # Guide to recreating UML diagrams in StarUML
    ├── screenshots/
    └── uml/                 # Mermaid source files (.mmd)
```

## How It Works

- **Database:** On startup, `database.init_app(app)` ensures `instance/` exists and runs `schema.sql` (`CREATE TABLE IF NOT EXISTS`). Every connection enables `PRAGMA foreign_keys = ON` and uses `sqlite3.Row` with `?` parameterized queries.
- **Authentication:** Passwords are hashed with `werkzeug.security.generate_password_hash` and verified with `check_password_hash`. Logging in clears any old session (`session.clear()`) and sets `user_id` and a fresh `_csrf_token`. Every protected route checks `@login_required` and filters all queries by `user_id`.

## Setup & Local Execution (Windows PowerShell)

Run these commands from inside `C:\Student_Assignment_Tracker`:

### 1. Create virtual environment

```powershell
py -3 -m venv .venv
```

*(If `py -3` is unavailable, use your Python 3 executable path with `-m venv .venv`.)*

### 2. Install packages

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### 3. Configure environment (optional)

Copy `.env.example` to `.env` if `.env` does not already exist and set a random `SECRET_KEY`. If `.env` is absent or uses a placeholder, `config.py` automatically falls back to an ephemeral per-process secret key.

### 4. Initialize and run the application

```powershell
.\.venv\Scripts\python.exe app.py
```

### 5. Open in Google Chrome

```text
http://127.0.0.1:5000
```

### 6. Seed demonstration data (optional)

```powershell
.\.venv\Scripts\python.exe seed_demo.py
```

Demo login credentials created by `seed_demo.py`:
- **Email:** `demo@example.com`
- **Password:** `Demo@12345`

### 7. Run automated tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### 8. Stop the application

Press `Ctrl + C` in the PowerShell terminal running `app.py`.
