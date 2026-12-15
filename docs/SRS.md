# Software Requirements Specification (SRS)
## Student Assignment & Deadline Tracker

---

## 1. Introduction

### 1.1 Purpose
This Software Requirements Specification (SRS) defines the functional, non-functional, technical, and data requirements for the **Student Assignment & Deadline Tracker**, a local database-driven web application designed for college students.

### 1.2 Intended Audience
This document is intended for the student developer, academic project evaluator, and instructors reviewing the architecture, scope, and verification of the system.

---

## 2. Problem Statement

College students regularly manage coursework across multiple subjects simultaneously, each with distinct deadlines, submission priorities, and completion stages. Relying on scattered notes, chat messages, or memory often leads to missed deadlines, last-minute rushes, and poor visibility into overdue work. Students need a simple, offline-capable local tool to organize subjects and track assignment deadlines in one place.

---

## 3. Project Objectives

1. Provide a centralized system to create and manage academic subjects and assignments.
2. Help students monitor assignment deadlines, priorities, and completion statuses.
3. Provide a dashboard that displays academic task progress and highlights overdue assignments.

---

## 4. Proposed Solution

The **Student Assignment & Deadline Tracker** is a local Flask web application backed by an embedded SQLite database (`sqlite3`). Each student registers an isolated account, organizes their subjects, creates assignments with due dates, priorities, and statuses, searches and filters tasks, and monitors urgent or overdue work via the Dashboard and Deadlines pages.

---

## 5. Scope

### 5.1 In Scope
- Student account registration, login, and logout.
- Subject creation, viewing, editing, and guarded deletion.
- Assignment creation, viewing, editing, deletion, and quick status updates.
- Dashboard summary statistics and 7-day upcoming deadline preview.
- Dedicated Deadlines view with Overdue and Upcoming sections.
- Multi-criteria search, filtering, and allowlisted sorting.

### 5.2 Out of Scope
The following features are explicitly excluded:
- AI integration or automated recommendations
- Email and SMS notifications
- Payment systems or subscriptions
- File-sharing or document upload systems
- Mobile application (native Android/iOS)
- External APIs or third-party cloud integrations
- Faculty or administrator management portals

---

## 6. Functional Requirements

| ID | Requirement | Description |
|---|---|---|
| **FR-01** | Student registration and login | Students can register with name, email, and password (min 8 chars, confirmed), log in with verified credentials, and log out securely. |
| **FR-02** | Subject CRUD | Students can view, add, edit, and delete their own subjects. Duplicate subject names per student (case-insensitive) are rejected. Deleting a subject with existing assignments is blocked. |
| **FR-03** | Assignment CRUD | Students can create, view, edit, and delete their own assignments linked to one of their subjects. |
| **FR-04** | Assignment deadline management | Assignments require a valid ISO `YYYY-MM-DD` due date. The `/deadlines` page separates active assignments into Overdue (with days overdue) and Upcoming (with days remaining), sorted by due date. |
| **FR-05** | Assignment status management | Each assignment has a status (`Pending`, `In Progress`, `Completed`) editable in the full form or via quick status update controls. |
| **FR-06** | Assignment priority management | Each assignment has a priority (`Low`, `Medium`, `High`) displayed with distinct visual badges and usable for sorting and filtering. |
| **FR-07** | Dashboard statistics | The `/dashboard` page displays Total, Pending, In Progress, Completed, and Overdue counts for the logged-in student, plus overdue items and the next 5 upcoming assignments due within 7 days. |
| **FR-08** | Assignment search and filtering | The `/assignments` page supports keyword search over title and description (escaping `%` and `_`), filters by subject, status, priority, and overdue-only combined with `AND`, and sorting by due date, priority, status, or newest added. |
| **FR-09** | Overdue assignment highlighting | Any assignment with `due_date < today` (server Python date) and `status != 'Completed'` is highlighted in red with an Overdue badge across Dashboard, Assignments, and Deadlines. |

---

## 7. Non-Functional Requirements

- **Usability:** Clean responsive web UI usable on desktop and mobile widths down to 360px, with accessible labels, visible focus states, and full core functionality even when JavaScript is disabled.
- **Security:** Werkzeug password hashing, per-session CSRF token validation (`hmac.compare_digest`) on every POST, strict per-user ownership checks returning HTTP 404 for unauthorized IDs, `HttpOnly` and `SameSite=Lax` session cookies, parameterized SQL queries (`?`), and Jinja autoescaping.
- **Reliability:** Persistent SQLite storage in `instance/assignments.db` with `PRAGMA foreign_keys = ON` and automatic schema initialization on startup.
- **Performance:** Indexed queries on `assignments(user_id, due_date)` and `assignments(user_id, status)` for fast local responses without external network calls.
- **Maintainability:** Modular separation across `config.py`, `database.py`, `schema.sql`, `app.py`, Jinja templates, static assets, and `tests/`.
- **Portability:** Runs locally offline on Windows with Python 3 and Google Chrome; no separate database server or external CDN required.
- **Data Validation:** All user inputs are validated server-side (lengths, date format, email format, priority/status allowlists, subject ownership) with client-side JS validation mirroring the same rules.

---

## 8. Technology Requirements

| Layer | Technology |
|---|---|
| Language | Python 3 (3.11) |
| Backend Framework | Flask 3.1.3 |
| Configuration | python-dotenv 1.2.4 |
| Database | SQLite via built-in `sqlite3` |
| Frontend | HTML5 (Jinja2), CSS3, Vanilla JavaScript |
| Testing | pytest 9.2.0 |
| Runtime Target | Localhost (`http://127.0.0.1:5000`) |

---

## 9. Database Design

### 9.1 `users`
- **Primary Key:** `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- **Columns:** `name` (`TEXT NOT NULL`), `email` (`TEXT NOT NULL UNIQUE COLLATE NOCASE`), `password_hash` (`TEXT NOT NULL`), `created_at` (`DATETIME`)

### 9.2 `subjects`
- **Primary Key:** `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- **Foreign Key:** `user_id` -> `users(id)` (`ON DELETE CASCADE`)
- **Constraints:** `UNIQUE (user_id, subject_name COLLATE NOCASE)`, `UNIQUE (id, user_id)`
- **Columns:** `subject_name` (`TEXT NOT NULL`), `subject_code` (`TEXT`), `created_at` (`DATETIME`)

### 9.3 `assignments`
- **Primary Key:** `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- **Foreign Keys:**
  - `user_id` -> `users(id)` (`ON DELETE CASCADE`)
  - `subject_id` -> `subjects(id)` (`ON DELETE RESTRICT`)
  - `(subject_id, user_id)` -> `subjects(id, user_id)` (`ON DELETE RESTRICT`, enforcing subject ownership at the schema level)
- **Columns:** `title` (`TEXT NOT NULL`), `description` (`TEXT`), `due_date` (`DATE NOT NULL`), `priority` (`TEXT CHECK IN ('Low','Medium','High')`), `status` (`TEXT CHECK IN ('Pending','In Progress','Completed')`), `created_at` (`DATETIME`), `updated_at` (`DATETIME`)
- **Indexes:** `idx_assignments_user_due_date (user_id, due_date)` and `idx_assignments_user_status (user_id, status)`

---

## 10. User Roles

- **Student:** The sole user role. Authenticated students can manage their own profile session, subjects, assignments, and deadlines. No user can read or modify another student's records.

---

## 11. System Limitations

- Runs as a single-machine local web application (`127.0.0.1:5000`); not configured for multi-server scaling or remote cloud hosting.
- Does not send automated email, push, or SMS deadline reminders.
- Does not support file attachments or collaborative group assignments.
