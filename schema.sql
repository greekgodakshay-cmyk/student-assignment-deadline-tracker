-- =====================================================================
-- Student Assignment & Deadline Tracker V2.0 — Normalized SQLite Schema
-- Preserves all V1.0 tables and adds multi-role institutional features.
-- =====================================================================

CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'STUDENT' CHECK (role IN ('ADMIN', 'STUDENT')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    usn TEXT,
    department TEXT,
    semester INTEGER CHECK (semester IS NULL OR (semester >= 1 AND semester <= 12)),
    section TEXT,
    last_login_at DATETIME,
    session_version INTEGER NOT NULL DEFAULT 1,
    failed_login_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_single_admin
    ON users (role) WHERE role = 'ADMIN';

CREATE UNIQUE INDEX IF NOT EXISTS idx_users_usn_unique
    ON users (UPPER(usn)) WHERE usn IS NOT NULL AND TRIM(usn) != '';

-- ---------------------------------------------------------------------
-- Legacy / Personal workspace tables (preserved intact for V1.0 compat)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    subject_name TEXT NOT NULL,
    subject_code TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    UNIQUE (user_id, subject_name COLLATE NOCASE),
    UNIQUE (id, user_id)
);

CREATE TABLE IF NOT EXISTS recurring_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    subject_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    priority TEXT NOT NULL DEFAULT 'Medium' CHECK (priority IN ('Low', 'Medium', 'High')),
    estimated_minutes INTEGER NOT NULL DEFAULT 60 CHECK (estimated_minutes >= 0 AND estimated_minutes <= 6000),
    frequency TEXT NOT NULL CHECK (frequency IN ('daily', 'weekly', 'monthly')),
    interval_value INTEGER NOT NULL DEFAULT 1 CHECK (interval_value >= 1 AND interval_value <= 30),
    start_date DATE NOT NULL,
    next_due_date DATE NOT NULL,
    end_date DATE,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id, user_id) REFERENCES subjects (id, user_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    subject_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    due_date DATE NOT NULL,
    priority TEXT NOT NULL DEFAULT 'Medium' CHECK (priority IN ('Low', 'Medium', 'High')),
    status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'In Progress', 'Completed')),
    estimated_minutes INTEGER NOT NULL DEFAULT 60,
    completed_at DATETIME,
    recurring_rule_id INTEGER,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (subject_id) REFERENCES subjects (id) ON DELETE RESTRICT,
    FOREIGN KEY (subject_id, user_id) REFERENCES subjects (id, user_id) ON DELETE RESTRICT,
    FOREIGN KEY (recurring_rule_id) REFERENCES recurring_rules (id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS subtasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    is_completed INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1)),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS attachments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL UNIQUE,
    content_type TEXT,
    file_size INTEGER NOT NULL DEFAULT 0,
    uploaded_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    assignment_id INTEGER,
    kind TEXT NOT NULL CHECK (kind IN (
        'overdue', 'due_today', 'upcoming',
        'official_assignment', 'submission', 'evaluation',
        'revision', 'announcement', 'message', 'deadline_extended', 'enrollment'
    )),
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    link_url TEXT,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    dedupe_key TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE CASCADE,
    UNIQUE (user_id, dedupe_key)
);

CREATE TABLE IF NOT EXISTS focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    assignment_id INTEGER,
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes >= 1 AND duration_minutes <= 180),
    mode TEXT NOT NULL DEFAULT 'focus' CHECK (mode IN ('focus', 'short_break', 'long_break')),
    client_session_key TEXT NOT NULL,
    completed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE SET NULL,
    UNIQUE (user_id, client_session_key)
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    description TEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------
-- V2.0 Institutional Academic Management Tables
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS academic_subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    code TEXT NOT NULL,
    description TEXT,
    semester INTEGER CHECK (semester IS NULL OR (semester >= 1 AND semester <= 12)),
    department TEXT,
    section TEXT,
    academic_year TEXT,
    color TEXT NOT NULL DEFAULT '#C9A44C',
    icon TEXT NOT NULL DEFAULT 'book',
    status TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Archived')),
    created_by INTEGER NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_academic_subjects_code_year
    ON academic_subjects (UPPER(code), COALESCE(academic_year, ''));

CREATE TABLE IF NOT EXISTS subject_enrollments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Removed')),
    enrolled_by INTEGER,
    enrolled_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    removed_at DATETIME,
    FOREIGN KEY (subject_id) REFERENCES academic_subjects (id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (enrolled_by) REFERENCES users (id) ON DELETE SET NULL,
    UNIQUE (subject_id, student_id)
);

CREATE TABLE IF NOT EXISTS official_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL,
    created_by INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    instructions TEXT,
    reference_material TEXT,
    attachment_original_name TEXT,
    attachment_stored_name TEXT,
    attachment_file_size INTEGER,
    attachment_content_type TEXT,
    priority TEXT NOT NULL DEFAULT 'Medium' CHECK (priority IN ('Low', 'Medium', 'High')),
    assigned_date DATE NOT NULL,
    deadline_date DATE NOT NULL,
    deadline_time TEXT NOT NULL DEFAULT '23:59',
    max_marks REAL NOT NULL DEFAULT 100 CHECK (max_marks > 0 AND max_marks <= 1000),
    estimated_minutes INTEGER NOT NULL DEFAULT 60 CHECK (estimated_minutes >= 0 AND estimated_minutes <= 6000),
    allow_late INTEGER NOT NULL DEFAULT 1 CHECK (allow_late IN (0, 1)),
    allow_resubmission INTEGER NOT NULL DEFAULT 1 CHECK (allow_resubmission IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Published', 'Archived')),
    published_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (subject_id) REFERENCES academic_subjects (id) ON DELETE RESTRICT,
    FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS assignment_recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    progress_status TEXT NOT NULL DEFAULT 'Assigned' CHECK (progress_status IN (
        'Assigned', 'In Progress', 'Submitted', 'Under Review',
        'Evaluated', 'Returned for Revision', 'Resubmitted'
    )),
    assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (assignment_id) REFERENCES official_assignments (id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users (id) ON DELETE CASCADE,
    UNIQUE (assignment_id, student_id)
);

CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    assignment_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL UNIQUE,
    file_size INTEGER NOT NULL CHECK (file_size > 0),
    file_type TEXT NOT NULL,
    content_type TEXT,
    sha256_hash TEXT,
    student_remarks TEXT,
    submitted_at DATETIME NOT NULL,
    is_late INTEGER NOT NULL DEFAULT 0 CHECK (is_late IN (0, 1)),
    evaluation_status TEXT NOT NULL DEFAULT 'Submitted' CHECK (evaluation_status IN (
        'Submitted', 'Under Review', 'Evaluated', 'Returned for Revision'
    )),
    marks REAL CHECK (marks IS NULL OR marks >= 0),
    feedback TEXT,
    evaluated_by INTEGER,
    evaluated_at DATETIME,
    FOREIGN KEY (assignment_id) REFERENCES official_assignments (id) ON DELETE CASCADE,
    FOREIGN KEY (student_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (evaluated_by) REFERENCES users (id) ON DELETE SET NULL,
    UNIQUE (assignment_id, student_id, version_number)
);

CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_by INTEGER NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'Normal' CHECK (priority IN ('Normal', 'Important', 'Urgent')),
    target_type TEXT NOT NULL DEFAULT 'all' CHECK (target_type IN ('all', 'department', 'semester', 'section', 'selected')),
    target_department TEXT,
    target_semester INTEGER,
    target_section TEXT,
    is_pinned INTEGER NOT NULL DEFAULT 0 CHECK (is_pinned IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'Published' CHECK (status IN ('Draft', 'Published', 'Archived')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS announcement_recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    read_at DATETIME,
    FOREIGN KEY (announcement_id) REFERENCES announcements (id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    UNIQUE (announcement_id, user_id)
);

CREATE TABLE IF NOT EXISTS direct_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id INTEGER NOT NULL,
    recipient_id INTEGER NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE,
    FOREIGN KEY (recipient_id) REFERENCES users (id) ON DELETE CASCADE
);

-- ---------------------------------------------------------------------
-- Discreet Student Personal Budget & Expense Tracker (Integer Paise!)
-- Strictly student-owned and invisible to Mentor/Admin.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS monthly_budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    year_month TEXT NOT NULL CHECK (LENGTH(year_month) = 7),
    budget_paise INTEGER NOT NULL DEFAULT 0 CHECK (budget_paise >= 0),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
    UNIQUE (user_id, year_month)
);

CREATE TABLE IF NOT EXISTS financial_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    tx_type TEXT NOT NULL CHECK (tx_type IN ('income', 'expense')),
    category TEXT NOT NULL,
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    tx_date DATE NOT NULL,
    note TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
);

-- Institutional audit trail (never logs passwords, hashes, financial values, or doc contents)
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER,
    actor_role TEXT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    summary TEXT NOT NULL,
    ip_address TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (actor_id) REFERENCES users (id) ON DELETE SET NULL
);

-- ---------------------------------------------------------------------
-- Indexes for fast queries under concurrent institutional traffic
-- ---------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_assignments_user_due_date ON assignments (user_id, due_date);
CREATE INDEX IF NOT EXISTS idx_assignments_user_status ON assignments (user_id, status);
CREATE INDEX IF NOT EXISTS idx_subtasks_assignment ON subtasks (assignment_id, user_id);
CREATE INDEX IF NOT EXISTS idx_attachments_assignment ON attachments (assignment_id, user_id);
CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications (user_id, is_read, created_at);
CREATE INDEX IF NOT EXISTS idx_focus_sessions_user ON focus_sessions (user_id, completed_at);
CREATE INDEX IF NOT EXISTS idx_recurring_rules_user_active ON recurring_rules (user_id, is_active, next_due_date);
CREATE INDEX IF NOT EXISTS idx_activity_logs_user_time ON activity_logs (user_id, created_at);

CREATE INDEX IF NOT EXISTS idx_users_role_active ON users (role, is_active);
CREATE INDEX IF NOT EXISTS idx_enrollments_student ON subject_enrollments (student_id, status);
CREATE INDEX IF NOT EXISTS idx_enrollments_subject ON subject_enrollments (subject_id, status);
CREATE INDEX IF NOT EXISTS idx_official_assignments_subject_status ON official_assignments (subject_id, status, deadline_date);
CREATE INDEX IF NOT EXISTS idx_recipients_student_status ON assignment_recipients (student_id, progress_status);
CREATE INDEX IF NOT EXISTS idx_recipients_assignment ON assignment_recipients (assignment_id, progress_status);
CREATE INDEX IF NOT EXISTS idx_submissions_assignment_student ON submissions (assignment_id, student_id, version_number DESC);
CREATE INDEX IF NOT EXISTS idx_submissions_eval_status ON submissions (evaluation_status, submitted_at DESC);
CREATE INDEX IF NOT EXISTS idx_announcements_status_created ON announcements (status, is_pinned DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_announcement_recipients_user ON announcement_recipients (user_id, is_read);
CREATE INDEX IF NOT EXISTS idx_direct_messages_recipient ON direct_messages (recipient_id, is_read, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_financial_tx_user_date ON financial_transactions (user_id, tx_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created ON audit_logs (created_at DESC, id DESC);
