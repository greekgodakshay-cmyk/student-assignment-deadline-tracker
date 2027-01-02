# Changelog — Student Assignment & Deadline Tracker

All notable changes to this project are documented here.

## [2.1.0] — Enterprise Operations, Security Hardening & Batch Analytics Upgrade

### Added
- **Observability & Operations Console (`/healthz`, `/readyz`, `/admin/system`)**:
  - Zero-PII JSON liveness (`/healthz`) and readiness (`/readyz` checking DB connectivity, WAL mode, and storage folder writability) probes.
  - Correlation ID (`X-Request-ID`) with strict input sanitization, response timing header (`X-Response-Time-Ms`), and thread-safe in-process runtime metrics (2xx/3xx/4xx/5xx, average latency, slow requests >= 500ms, uptime).
  - Enterprise System Health & Backup Console (`/admin/system`) displaying security posture checks, runtime telemetry, schema migrations, and WAL-safe backup management.
- **WAL-Safe SQLite Hot Backups (`database.py`)**:
  - `create_hot_backup()` using `sqlite3.Connection.backup()` with immediate `PRAGMA integrity_check`, SHA-256 checksum, deterministic retention pruning, and allowlisted path-jailed download endpoint (`/admin/system/backups/<filename>/download`).
- **Enterprise Admin Data Workflows (`blueprints/admin.py`)**:
  - **Bulk Student CSV Import & Directory Export** (`/admin/students/import-csv`, `/admin/students/export-csv`) with offline email policy enforcement, duplicate USN/email detection, Argon2id temp passwords displayed strictly once, formula-safe CSV export, and audit logging.
  - **Audit Log Pro** (`/admin/audit`): Search (LIKE-escaped), actor role filter, action filter, pagination, and formula-safe CSV export (`/admin/audit/export-csv`) that records the export event.
  - **Submissions Queue Pro** (`/admin/submissions`): Search/subject filtering, formula-safe CSV export (`/admin/submissions/export-csv`), SHA-256 preview, and **bulk evaluation** (`/admin/submissions/bulk-evaluate` for `Under Review` / `Returned for Revision`).
  - **Assignment Grading & Timeliness Analytics**: Mean, median, min, max, population std dev, score distribution histogram, and on-time/late/overdue breakdown on `/admin/assignments/<id>`.
- **Student iCalendar & Verification Receipts (`blueprints/student_v2.py`)**:
  - RFC 5545 offline `.ics` exports (`/my-assignments/calendar.ics` and `/my-assignments/<id>/calendar.ics`).
  - Printable/verifiable official submission receipt (`/submissions/<id>/receipt`) with receipt ID, IST timestamp, lateness badge, and full SHA-256 document checksum (strictly owner-scoped).
- **Enterprise Test Suite (`tests/test_enterprise.py`)**: Covers health/readiness probes, request IDs, session_version revocation, zip-bomb defense, backup/retention/RBAC, batch summary parity, CSV import/export safety, bulk evaluation, score stats, `.ics`, and receipts.

### Changed & Hardened
- **Eliminated N+1 queries**: Added `get_all_student_official_summaries()` batch aggregator used by Mentor Dashboard and Student Directory.
- **Atomic submission versioning**: Retries on concurrent `version_number` collisions and cleans up orphaned files if DB commit fails.
- **Tightened `validate_document_upload()`**: Cross-platform backslash normalization, zip compression-ratio guard, and streamed actual decompressed byte-limit enforcement (100 MB cap).
- **Unconditional `session_version` enforcement**: Missing or zero `session_version` in session cookies now immediately invalidates the session.
- **Hardened helpers**: Shared `escape_like()`, `sanitize_download_filename()`, `validate_internal_redirect()`, and `ics_escape()` applied across routes.
- **Data hygiene & audit completeness**: IST timestamps in `toggle_student_status`, orphaned material cleanup after assignment edit, existence checks on announcement pin/archive and legacy assignment conversion, and audit logging on CSV PII exports.
- **Test isolation**: `tests/conftest.py` now isolates `SUBMISSIONS_FOLDER`, `MATERIALS_FOLDER`, and `BACKUP_FOLDER` inside `tmp_path`.

## [2.0.0] — Institutional Academic Management Upgrade

### Added
- **Multi-role architecture (ADMIN / MENTOR & STUDENT)** using the single common login page with automatic database-backed role routing (`ADMIN` → `/admin`, `STUDENT` → `/dashboard`).
- **Unambiguous Administrator Promotion**: Safe idempotent migration promoted the existing `akshay aravind RV` account (`id=3`, `akshayaravind.rv@gmail.com`) to sole `ADMIN` without resetting password or modifying password hash. Enforced at DB level via partial unique index `idx_single_admin`.
- **Hardened Password & Session Security (`security.py`)**:
  - Memory-hard **Argon2id** hashing (`argon2-cffi`, 64 MiB, time_cost=2, parallelism=2) with transparent verify & upgrade-on-login for legacy Werkzeug `scrypt` hashes.
  - Session fixation rotation on login, `session_version` instant revocation on disable or password change, idle timeout (60 min), absolute timeout (12 h), soft User-Agent fingerprint binding, `HttpOnly`, `SameSite=Lax`, CSRF tokens on every POST.
  - Account brute-force lockout (5 consecutive failures → 15 min lock) and thread-safe sliding-window rate limiting (`429 Too Many Requests` + `Retry-After`).
  - Hardened HTTP response headers (`Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Cross-Origin-Opener-Policy`, `Permissions-Policy`, `Cache-Control: no-store` on sensitive routes).
- **Traffic & Concurrency Resilience (`serve.py`, `database.py`)**:
  - SQLite `WAL` journal mode, `synchronous=NORMAL`, `busy_timeout=10000`, `cache_size=-16000`, `temp_store=MEMORY`, `PRAGMA foreign_keys=ON` on every connection.
  - Production multi-threaded **Waitress WSGI** server launcher (`serve.py`) with 16 worker threads, 200 connection limit, backlog 256, and debug disabled.
- **Offline Email Validation & Domain Policy**:
  - `email-validator` offline syntax validation (`check_deliverability=False`) rejecting `.in`, `.gov`, `.gov.in`, `.ac.in`, `.co.in` case-insensitively on new registrations and email changes while allowing domains like `@inside.com`, `@gmail.com`, `@university.edu`.
  - All existing registered accounts (including legacy `.in` domains) grandfathered for login.
- **Mentor / Admin Portal (`blueprints/admin.py`)**: Dashboard (10 clickable KPI cards + completion ring), Student Management (search, filters, sorting, pagination, profile view, disable/reactivate, private academic messaging), Official Subject Management & bulk enrollment, Official Assignment Creation/Publishing/Drafts/Deadline Extension/Duplication/Archiving/CSV Export, Submission Review & Evaluation, Targeted Announcements, Institutional Analytics, Audit Log, Profile, and Legacy Record Converter.
- **Student Official Academic Experience (`blueprints/student_v2.py`)**: Enrolled Subjects, Official Assignments with countdowns (IST), drag-and-drop versioned document uploads (PDF, DOCX, TXT, PPTX, XLSX up to 20 MB with magic-byte & OOXML container validation blocking executables & macros), Marks & Feedback view, Announcements & Mentor Messages, Profile completion & password change, Official Academic Analytics, and Global Search.
- **Discreet Student Personal Budget & Expense Tracker (`blueprints/budget.py`)**: Subtle wallet icon access (`Personal Budget`), exact **integer paise** arithmetic (INR `₹`), monthly budgets, income/expense CRUD, category breakdown, daily spending allowance, overspending warning, month navigation, and formula-safe CSV export. Strictly `@student_required` — Admin receives `403 Forbidden`.
- **UI/UX, Motion & Restrained 3D Interactions (`static/css/v2.css`, `static/js/v2.js`)**: Preserved black / royal-gold / clean-white visual identity, dark/light/system themes, existing logo and backgrounds, `prefers-reduced-motion` support, subtle 3–4° cursor-responsive 3D card tilt, stacked-document upload illustration, progress rings, count-up animations, scroll reveals, show/hide password toggles, strength meter, and duplicate-submit guard.
- **Custom `403.html` & `429` handlers**, `time_utils.py` (`Asia/Kolkata` IST timestamps), `tests/test_v2_complete.py`.

### Fixed
- Fixed `AUTH_LABEL` in `config.py` from `"Sign "` to `"Sign In"`.
- Fixed `preferences-reduced-motion` handling in `templates/base.html` and `static/css/v2.css`.
- Fixed `tests/test_security_and_web.py` hash prefix assertion to accept `$argon2id$`.

## [1.0.0] — Initial Personal Assignment Tracker
- Flask + SQLite personal assignment tracker with Academic Radar, subtasks, attachments, calendar, deadlines, workload analysis, recurring rules, focus timer, PDF export, activity history, and dark/light/system themes.
