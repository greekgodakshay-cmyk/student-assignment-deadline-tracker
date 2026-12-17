# Student Assignment & Deadline Tracker
## Software Engineering Project Documentation (VTU 5th Semester)

---

## 1. Project Title

**Student Assignment & Deadline Tracker**

---

## 2. Abstract

The **Student Assignment & Deadline Tracker** is a local-first web application developed using Python Flask, HTML5/CSS3, Vanilla JavaScript, and SQLite (`sqlite3`) to help college students organize academic subjects, track assignments, monitor upcoming deadlines, and identify overdue coursework in a single structured workspace. Unlike cloud-hosted productivity tools or spreadsheet checklists, the system executes locally on `http://127.0.0.1:5000` without external server dependencies or XAMPP. Each student registers an isolated account backed by salted password hashing (`Werkzeug`), per-session CSRF verification, parameterized SQL queries, and schema-enforced foreign key ownership checks.

---

## 3. Introduction

College students concurrently pursue multiple courses every semester, each involving assignments, lab records, quizzes, and project deliverables with independent due dates and priorities. Managing these academic tasks across informal channels such as messaging apps, notebooks, or scattered reminders increases the likelihood of missed deadlines and unbalanced workloads. The **Student Assignment & Deadline Tracker** addresses this need through a three-tier local web architecture offering authenticated per-student isolation, subject categorization, multi-criteria filtering, and real-time overdue classification.

---

## 4. Problem Statement

Students frequently miss coursework submission deadlines or struggle to prioritize urgent tasks because subject information, assignment instructions, completion states, and due dates are not stored in a unified, queryable system. Existing manual or paper-based methods lack automatic overdue detection, status filtering, and per-subject integrity constraints. A lightweight, offline-capable, database-backed web application is needed to track subjects, assignments, and deadlines reliably on a student's local workstation.

---

## 5. Objectives

1. Provide secure student account registration, login, and session management with hashed password storage and CSRF protection.
2. Enable structured subject creation, editing, and guarded deletion (`ON DELETE RESTRICT` when assignments reference a subject).
3. Support full CRUD operations (Create, Read, Update, Delete) and one-click completion status updates (`Pending`, `In Progress`, `Completed`) for assignments.
4. Provide a central Dashboard summarizing counts (`Total`, `Pending`, `In Progress`, `Completed`, `Overdue`), completion percentage, overdue items, and upcoming 7-day deadlines.
5. Separate overdue and upcoming active assignments on a dedicated Deadlines view with days overdue / days remaining calculations.
6. Support search, multi-filter combinations (`subject_id`, `status`, `priority`, `overdue`), and allowlisted sorting across assignment listings.

---

## 6. Existing System

In conventional informal workflows:
- Assignments and submission dates are recorded in ad-hoc notebooks, mobile notes, or static spreadsheets.
- There is no automatic server-side highlighting of overdue assignments relative to the current date.
- Sorting or filtering simultaneously by subject, priority, status, and keyword requires manual inspection.
- No relational integrity or user-scoped validation protects subject-to-assignment links.

---

## 7. Proposed System

The proposed **Student Assignment & Deadline Tracker** provides:
- A responsive browser interface rendered via Jinja2 templates (`templates/*.html`) with `System`, `Light`, and `Dark` theme switching and client-side form validation (`static/js/script.js`).
- A Flask application backend (`app.py`, `config.py`) enforcing authentication decorators, per-session CSRF token validation (`hmac.compare_digest`), server-side input validation, and strict record ownership checks.
- An embedded SQLite database (`instance/assignments.db`, initialized from `schema.sql` via `database.py`) with foreign-key constraints enabled on every connection (`PRAGMA foreign_keys = ON`).

---

## 8. Hardware Requirements

| Component | Minimum Specification |
|---|---|
| **Processor** | Dual-core x64 CPU (e.g., Intel Core i3 / Intel Core 5 or equivalent) |
| **Memory (RAM)** | 4 GB RAM minimum (8 GB+ recommended) |
| **Storage** | 250 MB free disk space for Python environment and SQLite database |
| **Display** | 1280 × 720 or higher (responsive layout supports widths down to 360px) |

---

## 9. Software Requirements

| Component | Requirement |
|---|---|
| **Operating System** | Windows 10 / Windows 11 (or Linux / macOS) |
| **Python Runtime** | Python 3.11+ |
| **Web Browser** | Google Chrome, Microsoft Edge, or any modern standards-compliant browser |
| **External Server Stack** | None required (no XAMPP, Apache, PHP, or external DB daemon) |

---

## 10. Technology Stack

| Layer | Technology & Version Used in Project |
|---|---|
| **Backend Language** | Python 3.11 (`C:\Student_Assignment_Tracker\.venv`) |
| **Web Framework** | Flask `3.1.3` (with Jinja2 `3.1.6`, Werkzeug `3.1.9`) |
| **Configuration Management** | `python-dotenv` `1.2.4` + `Config` class (`config.py`) |
| **Database Engine** | SQLite 3 via Python built-in `sqlite3` module (`instance/assignments.db`) |
| **Frontend Markup & Styling** | HTML5, CSS3 (`static/css/style.css`), Vanilla JavaScript (`static/js/script.js`) |
| **Automated Testing** | `pytest` `9.2.0` with Flask test client |

---

## 11. System Architecture

The application follows a three-tier local client-server architecture executed on localhost (`http://127.0.0.1:5000`):

1. **Client Tier:** A local web browser renders Jinja2 HTML5 pages styled with CSS3 and enhanced with Vanilla JavaScript for form validation, delete confirmation dialogs, flash auto-dismissal, and theme persistence (`localStorage`). All core workflows continue functioning even if JavaScript is disabled.
2. **Application Tier (`app.py`, `config.py`, `database.py`):** Flask handles HTTP routing, session cookies, CSRF validation (`load_user_and_verify_csrf`), Werkzeug password verification, business logic (7-day upcoming window, overdue calculations), and input validation.
3. **Data Tier (`instance/assignments.db`, `schema.sql`):** SQLite stores `users`, `subjects`, and `assignments` tables locally with foreign keys, `CHECK` constraints, and query indexes.

![System Architecture Diagram](diagrams/system_architecture.png)

*(Vector export: [`diagrams/system_architecture.svg`](diagrams/system_architecture.svg) | Source: [`uml_source/system_architecture.puml`](uml_source/system_architecture.puml))*

---

## 12. Functional Requirements

| ID | Feature | Implemented Behavior (`app.py`) |
|---|---|---|
| **FR-01** | Student Registration, Login & Logout | `/register` creates users with unique case-insensitive email and hashed passwords (min 8 chars). `/login` authenticates and initializes `_csrf_token`; `/logout` clears session via POST. |
| **FR-02** | Subject Management | `/subjects`, `/subjects/add`, `/subjects/edit/<id>`, `/subjects/delete/<id>` manage per-user subjects. Duplicate names per user (case-insensitive) are rejected; deleting a subject referenced by assignments is blocked. |
| **FR-03** | Assignment CRUD | `/assignments/add`, `/assignments/edit/<id>`, `/assignments/delete/<id>` create, modify, and delete user assignments tied to verified owned subjects. |
| **FR-04** | Assignment Search, Filter & Sort | `/assignments` filters by escaped `LIKE` keyword (`q` matching title/description), `subject_id`, `status`, `priority`, `overdue=1`, and allowlisted sorts (`due_asc`, `priority`, `status`, `newest`). |
| **FR-05** | Quick Status Updates | `/assignments/status/<id>` updates status to `Pending`, `In Progress`, or `Completed`, updates `updated_at`, and redirects to the caller (`assignments`, `dashboard`, or `deadlines`). |
| **FR-06** | Academic Dashboard | `/dashboard` displays Total, Pending, In Progress, Completed, and Overdue metrics, overdue rows (up to 5), and assignments due within the next 7 days (up to 5). |
| **FR-07** | Deadline Tracker | `/deadlines` lists incomplete overdue tasks with `days_overdue` alongside upcoming tasks with `days_left` sorted by due date. |

---

## 13. Non-Functional Requirements

- **Security:** Salted Werkzeug password hashing (`generate_password_hash` / `check_password_hash`), constant-time session CSRF comparison (`hmac.compare_digest`) on all POST requests, `HttpOnly` and `SameSite=Lax` session cookies, parameterized SQL queries (`?`), Jinja2 HTML escaping, and strict user ownership checks (`abort(404)` on cross-user access).
- **Data Integrity:** `PRAGMA foreign_keys = ON` on every connection, `CHECK` constraints on `priority` and `status`, `UNIQUE(user_id, subject_name COLLATE NOCASE)`, and composite FK `(subject_id, user_id) -> subjects(id, user_id) ON DELETE RESTRICT`.
- **Usability & Accessibility:** Semantic form labels, responsive grids, keyboard/screen-reader `role="alert"` and `role="progressbar"` attributes, and `System`/`Light`/`Dark` themes.
- **Performance:** Composite indexes `idx_assignments_user_due_date (user_id, due_date)` and `idx_assignments_user_status (user_id, status)`.
- **Offline Reliability:** Zero external CDN dependencies or cloud APIs; runs self-contained on `127.0.0.1:5000`.

---

## 14. UML Diagrams

All UML diagrams are stored in `docs/diagrams/` (`.png` and `.svg`) with reproducible PlantUML sources in `docs/uml_source/`. *(Note: Native StarUML `.mdj` files cannot be generated deterministically via text CLI; see [`STARUML_GUIDE.md`](STARUML_GUIDE.md) alongside the `.puml` sources and `.svg`/`.png` exports for manual StarUML entry.)*

### 14.1 Use Case Diagram
![Use Case Diagram](diagrams/use_case_diagram.png)
Source: [`uml_source/use_case_diagram.puml`](uml_source/use_case_diagram.puml) | SVG: [`diagrams/use_case_diagram.svg`](diagrams/use_case_diagram.svg)

### 14.2 Activity Diagram
![Activity Diagram](diagrams/activity_diagram.png)
Source: [`uml_source/activity_diagram.puml`](uml_source/activity_diagram.puml) | SVG: [`diagrams/activity_diagram.svg`](diagrams/activity_diagram.svg)

### 14.3 Sequence Diagram (Assignment Creation)
![Sequence Diagram](diagrams/sequence_diagram.png)
Source: [`uml_source/sequence_diagram.puml`](uml_source/sequence_diagram.puml) | SVG: [`diagrams/sequence_diagram.svg`](diagrams/sequence_diagram.svg)

### 14.4 Class & Module Structure Diagram
The backend uses procedural Flask functions in `app.py` and `database.py`, with `Config` (`config.py`) as the single runtime Python class and `sqlite3.Row` table structures representing persistent records.
![Class Diagram](diagrams/class_diagram.png)
Source: [`uml_source/class_diagram.puml`](uml_source/class_diagram.puml) | SVG: [`diagrams/class_diagram.svg`](diagrams/class_diagram.svg)

### 14.5 Entity Relationship Diagram
![ER Diagram](diagrams/er_diagram.png)
Source: [`uml_source/er_diagram.puml`](uml_source/er_diagram.puml) | SVG: [`diagrams/er_diagram.svg`](diagrams/er_diagram.svg)

### 14.6 System Architecture Diagram
See Section 11 above ([`diagrams/system_architecture.png`](diagrams/system_architecture.png)).

---

## 15. Database Design

Defined in `schema.sql` and initialized via `database.init_db(app)`:

1. **`users`**: `id` (`INTEGER PK AUTOINCREMENT`), `name` (`TEXT NOT NULL`), `email` (`TEXT NOT NULL UNIQUE COLLATE NOCASE`), `password_hash` (`TEXT NOT NULL`), `created_at` (`DATETIME DEFAULT CURRENT_TIMESTAMP`).
2. **`subjects`**: `id` (`INTEGER PK AUTOINCREMENT`), `user_id` (`INTEGER NOT NULL FK -> users.id ON DELETE CASCADE`), `subject_name` (`TEXT NOT NULL`), `subject_code` (`TEXT`), `created_at` (`DATETIME`), `UNIQUE(user_id, subject_name COLLATE NOCASE)`, `UNIQUE(id, user_id)`.
3. **`assignments`**: `id` (`INTEGER PK AUTOINCREMENT`), `user_id` (`INTEGER NOT NULL FK -> users.id ON DELETE CASCADE`), `subject_id` (`INTEGER NOT NULL FK -> subjects.id ON DELETE RESTRICT`), `title` (`TEXT NOT NULL`), `description` (`TEXT`), `due_date` (`DATE NOT NULL`), `priority` (`TEXT CHECK ('Low','Medium','High')`), `status` (`TEXT CHECK ('Pending','In Progress','Completed')`), `created_at`, `updated_at`, composite FK `(subject_id, user_id) -> subjects(id, user_id) ON DELETE RESTRICT`, plus indexes `idx_assignments_user_due_date` and `idx_assignments_user_status`.

---

## 16. Implementation Details

- **`config.py`**: Loads environment variables via `dotenv.load_dotenv()`, defines `Config` (`SECRET_KEY`, `DATABASE_PATH`, `DEBUG`, `SESSION_COOKIE_HTTPONLY`, `SESSION_COOKIE_SAMESITE`, `SESSION_COOKIE_SECURE`).
- **`database.py`**: Opens SQLite connections with `sqlite3.Row` and `PRAGMA foreign_keys = ON`, provides Flask `g`-scoped `get_db()` and teardown `close_db()`, and executes `schema.sql` on initialization.
- **`app.py`**: Implements `create_app(test_config=None)` registering `before_request` user loading & CSRF validation (`load_user_and_verify_csrf`), template globals (`csrf_token`, `current_user`, `today_iso`), `@login_required`, form validators (`_validate_assignment_form`), ownership guards (`_get_owned_subject_or_404`, `_get_owned_assignment_or_404`), LIKE wildcard escaping (`_escape_like`), all web routes, and `400`/`404`/`500` error handlers.
- **`seed_demo.py`**: Optional standalone script creating an idempotent demo student (`demo@example.com`) with sample subjects and assignments for academic demonstration.
- **`templates/` & `static/`**: Ten Jinja2 templates extending `base.html`, paired with `static/css/style.css` and `static/js/script.js`.

---

## 17. Testing Methodology

1. **Automated Unit & Integration Testing (`pytest`):** All tests run via Flask's `test_client` against isolated temporary SQLite files (`tmp_path / "test_assignments.db"` configured in `tests/conftest.py`), preventing any modification to `instance/assignments.db`.
2. **Test Scope:** Covers authentication/session security (`tests/test_auth.py`), subject CRUD and deletion rules (`tests/test_subjects.py`), assignment CRUD, filtering, overdue computation, and database reopening persistence (`tests/test_assignments.py`), as well as homepage/404 status codes, dashboard summary counts, password hashing, `PRAGMA foreign_keys` integrity checks, SQL injection resistance, and session cookie attributes (`tests/test_security_and_web.py`).
3. **Live HTTP Verification:** Tested against the running Flask server (`python app.py` on `http://127.0.0.1:5000`).

---

## 18. Test Cases and Actual Results

Automated execution command:

```powershell
python -m pytest tests/ -v
```

**Actual Measured Result:** **24 passed, 0 failed, 0 skipped** in **14.29s** (full log in [`testing/test_execution.txt`](testing/test_execution.txt); detailed breakdown in [`testing/test_report.md`](testing/test_report.md)).

| Category | Test File | Tests Executed | Passed | Failed |
|---|---|---|---|---|
| Authentication & Session | `tests/test_auth.py` | 8 | 8 | 0 |
| Subject Management | `tests/test_subjects.py` | 5 | 5 | 0 |
| Assignment Management & Deadlines | `tests/test_assignments.py` | 6 | 6 | 0 |
| DB Integrity, Security & Web Routes | `tests/test_security_and_web.py` | 5 | 5 | 0 |
| **Total** | **`tests/`** | **24** | **24** | **0** |

---

## 19. Advantages

- Self-contained local execution with zero cloud account or external database setup (no XAMPP required).
- Strong security defaults for a student web app: hashed passwords, CSRF tokens, parameterized SQL, strict ownership isolation, and database-enforced foreign keys.
- Clean separation between urgent overdue tasks, 7-day upcoming work, and completed assignments.
- Full keyboard-friendly form workflow working even without JavaScript.

---

## 20. Limitations

- Designed for single-machine localhost usage (`127.0.0.1:5000`); not provisioned for multi-tenant cloud hosting.
- Does not send automated email, SMS, or push notifications outside the web interface.
- Does not store uploaded assignment PDFs or support shared multi-student group tasks.

---

## 21. Future Enhancements

- Export assignment schedules to standard `.ics` (iCalendar) or `.csv` formats.
- Desktop reminder notifications or configurable lead-time warnings.
- Rich assignment attachments and recurring weekly lab/homework templates.

---

## 22. Conclusion

The **Student Assignment & Deadline Tracker** meets all defined academic objectives for the VTU 5th Semester Software Engineering project. Using Python Flask, HTML5/CSS3/Vanilla JavaScript, and SQLite, the implemented application delivers reliable coursework organization, deadline tracking, automated verification (`24/24` pytest cases passing), and complete UML and academic documentation aligned strictly with the working codebase.

---

## 23. References

1. Flask Documentation — Pallets Projects: https://flask.palletsprojects.com/
2. Python `sqlite3` Standard Library Documentation — Python Software Foundation: https://docs.python.org/3/library/sqlite3.html
3. Werkzeug Security Helpers Documentation — Pallets Projects: https://werkzeug.palletsprojects.com/en/stable/utils/#module-werkzeug.security
4. Pytest Documentation: https://docs.pytest.org/
5. Jinja2 Template Designer Documentation — Pallets Projects: https://jinja.palletsprojects.com/
