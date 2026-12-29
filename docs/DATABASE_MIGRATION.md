# Database Migration Guide (V1.0 → V2.0)

## Safety Principles
1. **Non-destructive & Additive**: No legacy tables (`users`, `subjects`, `assignments`, `subtasks`, `attachments`, `focus_sessions`, `recurring_rules`, `activity_logs`) are dropped or emptied.
2. **Idempotent**: Re-running `database.init_db(app)` or `database.migrate_db(conn)` multiple times produces zero duplicate rows or schema errors.
3. **Versioned Tracking**: Every structural migration is recorded in `schema_migrations`.
4. **Password Preservation**: Existing Werkzeug `scrypt` password hashes are untouched during migration. Valid logins transparently upgrade individual hashes to Argon2id.
5. **Verified Dry-Run**: Migrations were validated on a disposable copy of `instance/assignments.db` before touching the active database.

## Migrations Applied
| Version | Description |
|---------|-------------|
| `v2_001_users_rbac` | Adds `role`, `is_active`, `usn`, `department`, `semester`, `section`, `last_login_at`, `session_version`, `failed_login_attempts`, `locked_until`, `updated_at` to `users`. Adds partial unique indexes `idx_single_admin` (at most 1 ADMIN) and `idx_users_usn_unique`. |
| `v2_002_notifications_expand` | Safely rebuilds `notifications` to expand `kind` CHECK constraint (adding `official_assignment`, `submission`, `evaluation`, `revision`, `announcement`, `message`, `deadline_extended`, `enrollment`) and add `link_url`, copying all existing rows verbatim. |
| `v2_003_promote_akshay_admin` | Locates the single unambiguous existing `akshay aravind RV` row (`id=3`, `akshayaravind.rv@gmail.com`) and sets `role = 'ADMIN'`. All other accounts stay `STUDENT`. Logs audit entry. |

## New V2.0 Tables
- `schema_migrations`
- `academic_subjects`
- `subject_enrollments`
- `official_assignments`
- `assignment_recipients`
- `submissions`
- `announcements`
- `announcement_recipients`
- `direct_messages`
- `monthly_budgets`
- `financial_transactions`
- `audit_logs`

## Concurrency Pragmas (Applied on Every Connection)
- `PRAGMA foreign_keys = ON`
- `PRAGMA journal_mode = WAL`
- `PRAGMA synchronous = NORMAL`
- `PRAGMA busy_timeout = 10000`
- `PRAGMA temp_store = MEMORY`
- `PRAGMA cache_size = -16000`

## Rollback / Recovery
A complete pre-upgrade backup (code + `instance/assignments.db`) is preserved outside the repository at:
`%USERPROFILE%\OneDrive\Documents\Student_Assignment_Tracker_BACKUP_v1`
