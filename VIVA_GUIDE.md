# Viva Preparation Guide — Student Assignment & Deadline Tracker V2.0

A concise, examiner-ready explanation of how the application works under the hood.

---

### 1. Why Flask?
Flask is a lightweight, modular Python micro-framework. It gives full control over database queries, security headers, authentication, RBAC decorators, and Blueprint organization without hiding logic behind heavy magic—ideal for demonstrating core Software Engineering principles.

### 2. Why SQLite (with WAL Mode)?
SQLite requires zero external server setup, keeping the app 100% local and offline-ready for lab demos. Enabling **Write-Ahead Logging (`WAL`)**, `synchronous=NORMAL`, and `busy_timeout=10000` allows concurrent readers and writers under multi-threaded Waitress traffic without `database is locked` errors.

### 3. How Authentication & Password Hashing Work
- New passwords use **Argon2id** (`argon2-cffi`, memory-hard 64 MiB), the OWASP-recommended algorithm resistant to GPU brute-force attacks.
- Legacy V1.0 Werkzeug `scrypt` hashes continue working seamlessly; on successful login they are **transparently upgraded to Argon2id** without resetting anyone's password.
- Public registration enforces **offline RFC email syntax validation** (`email-validator`, `check_deliverability=False`) and blocks `.in`, `.gov`, `.gov.in`, `.ac.in`, `.co.in` suffixes case-insensitively while allowing domains like `@inside.com`. Existing accounts are grandfathered for login.
- **Note**: Offline validation verifies syntax & policy—it cannot prove that an inbox exists.

### 4. How Authorization (RBAC) Differs from Authentication
- *Authentication* proves who you are (login). *Authorization* proves what you may access (`@admin_required`, `@student_required`, and SQL ownership checks).
- Every protected route verifies role & ownership independently on the server—hiding buttons in HTML is never relied upon.
- The sole `ADMIN` role is enforced both in Python and in SQLite via `CREATE UNIQUE INDEX idx_single_admin ON users (role) WHERE role = 'ADMIN'`.

### 5. How Sessions & Traffic Protection Work
- On login, the previous session is cleared and rotated (defeats session fixation) with `HttpOnly`, `SameSite=Lax`, CSRF token rotation, idle timeout (60 min), absolute timeout (12 h), soft User-Agent fingerprint, and `session_version`.
- Disabling a student or changing a password increments `session_version`, **immediately invalidating all active browser sessions**.
- A thread-safe **sliding-window rate limiter** guards `/login`, `/register`, and overall IP requests (`429 Too Many Requests` + `Retry-After`).
- **Waitress WSGI** (`serve.py`) serves concurrent requests across a 16-thread pool with debug disabled.

### 6. Database Relationships
- `academic_subjects` 1—N `subject_enrollments` N—1 `users` (prevents duplicate enrollments with `UNIQUE (subject_id, student_id)`; removals set `status='Removed'` to preserve history).
- `official_assignments` 1—N `assignment_recipients` N—1 `users`.
- `submissions` stores **versioned uploads** (`UNIQUE (assignment_id, student_id, version_number)`), keeping every resubmission intact.
- `monthly_budgets` and `financial_transactions` are strictly linked to `user_id` (students only).

### 7. Document Uploads & Security
- Allowed formats for official submissions: **PDF, DOCX, TXT, PPTX, XLSX** (max 20 MB configurable).
- Server validates **extension**, **magic bytes** (`%PDF-`, `PK\x03\x04`), **OOXML archive structure** (required XML files), rejects **executables** (`MZ`, `ELF`, `#!`), **macro-enabled docs** (`vbaProject.bin`, `.docm/.xlsm/.pptm`), and **zip bombs/path traversal**.
- Files are stored outside static folders under random UUID filenames (`instance/submissions/`). Downloads verify ownership/role via Flask.

### 8. Assignment Allocation, Lateness & Analytics
- Publishing an official assignment materializes `assignment_recipients` rows for target students and creates deduplicated notifications.
- **Lateness** is calculated strictly on the server using `Asia/Kolkata` (IST) timestamp (`time_utils.py`).
- **Completion %** = distinct assigned published tasks with a qualifying submission ÷ total applicable published assignments × 100. Multiple resubmission versions never double-count. Marks remain strictly separate from completion %.

### 9. Academic Radar Formula
Each active personal task is scored deterministically from 4 factors:
1. Deadline proximity (up to 65 pts; overdue scales higher)
2. Priority (High=30, Medium=18, Low=8)
3. Estimated workload (0–15 pts)
4. Continuity bonus (+6 pts for In Progress)

### 10. How Personal Finances Stay Isolated
- Every `/budget/*` route is protected by `@student_required` — even the `ADMIN` receives **403 Forbidden**.
- All money is stored as **integer paise** (e.g., ₹150.50 → `15050`) to eliminate floating-point rounding drift (`0.1 + 0.2 != 0.3`).
- Financial data is excluded from mentor dashboards, institutional analytics, academic CSV exports, and audit logs.

### 11. Likely Examiner Questions
1. *Why not use MD5 or SHA-256 for passwords?* → Too fast on GPUs and unsalted by default. Argon2id is salted and memory-hard.
2. *What prevents a student from sending `role=ADMIN` in POST data?* → Public `/register` ignores any client `role` field and hardcodes `'STUDENT'`, plus SQLite enforces at most one `ADMIN`.
3. *How do you prevent SQL injection and XSS?* → Parameterized `?` queries everywhere, Jinja2 auto-escaping, and CSP headers.
4. *How do you prevent CSV formula injection?* → Prefixing exported cells starting with `=`, `+`, `-`, `@`, `\t`, or `\r` with `'`.
5. *Limitations & future scope?* → Single-node SQLite suits lab/department demos (~dozens to hundreds of users). For university-wide deployment, migrate to PostgreSQL + Redis rate-limit store + HTTPS reverse proxy (Nginx/IIS) + SMTP email verification.
