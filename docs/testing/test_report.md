# Automated Test Report — Student Assignment & Deadline Tracker

## 1. Execution Summary

| Metric | Value |
|---|---|
| **Command** | `python -m pytest tests/ -v` |
| **Python Environment** | `C:\Student_Assignment_Tracker\.venv\Scripts\python.exe` (Python 3.11.16, pytest 9.2.0) |
| **Total Tests Collected** | **24** |
| **Tests Passed** | **24** |
| **Tests Failed** | **0** |
| **Tests Skipped** | **0** |
| **Execution Time** | **14.29s** |
| **Database Isolation** | Temporary per-test SQLite DB (`tmp_path / "test_assignments.db"`); `instance/assignments.db` untouched |
| **Verbatim Log** | [`test_execution.txt`](test_execution.txt) |

---

## 2. Test Categories & Results

### A. Authentication & Session Tests (`tests/test_auth.py` — 8 tests)
- `test_register_success` — PASSED
- `test_register_duplicate_email_rejected_case_insensitive` — PASSED
- `test_register_weak_password_and_mismatch_rejected` — PASSED
- `test_login_wrong_password_rejected_with_generic_message` — PASSED
- `test_protected_routes_redirect_when_logged_out` — PASSED
- `test_login_ignores_external_next_parameter` — PASSED
- `test_logout_clears_session` — PASSED
- `test_csrf_missing_and_invalid_rejected` — PASSED

### B. Subject Management Tests (`tests/test_subjects.py` — 5 tests)
- `test_add_edit_delete_subject` — PASSED
- `test_duplicate_subject_rejected_case_insensitive` — PASSED
- `test_subject_validation_rejects_empty_and_overlong_name` — PASSED
- `test_delete_subject_with_assignments_is_blocked` — PASSED
- `test_subject_ownership_isolation` — PASSED

### C. Assignment Management & Persistence Tests (`tests/test_assignments.py` — 6 tests)
- `test_assignment_crud_and_quick_status` — PASSED
- `test_assignment_validation_rejects_invalid_inputs` — PASSED
- `test_assignment_ownership_isolation` — PASSED
- `test_overdue_logic_dashboard_and_deadlines` — PASSED
- `test_search_like_escaping_and_combined_filters` — PASSED
- `test_persistence_across_reopening_database` — PASSED

### D. Database Integrity, Security & Web Application Tests (`tests/test_security_and_web.py` — 5 tests)
- `test_homepage_and_error_status_codes` — PASSED (logged-out/logged-in `/` redirects, 200 OK `/login`, `/register`, `/dashboard`, 404 handling)
- `test_dashboard_summary_counts_and_sort_options` — PASSED (completion percentage, overdue summary count, allowlisted sort options)
- `test_password_hashed_and_foreign_keys_enforced` — PASSED (Werkzeug salted password hashes, `PRAGMA foreign_keys = ON`, `IntegrityError` on orphan inserts or referenced subject deletion)
- `test_sql_injection_attempts_safely_handled` — PASSED (parameterized login and assignment search queries)
- `test_session_cookie_flags_and_unauthenticated_post_blocked` — PASSED (`HttpOnly`, `SameSite=Lax`, unauthenticated POST rejection)

---

## 3. Remaining Testing Limitations

- **Client-side JavaScript validation (`static/js/script.js`):** Automated pytest tests exercise the Flask backend and rendered HTML via Flask's test client; browser DOM execution, CSS theme switching (`System`/`Light`/`Dark`), and client-side form alerts require interactive browser verification.
- **Scale & Concurrency:** Tested for single-student local SQLite usage (`http://127.0.0.1:5000`); concurrent multi-process write contention is out of scope for the embedded SQLite architecture.
