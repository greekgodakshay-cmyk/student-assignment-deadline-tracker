# Test Report — Student Assignment & Deadline Tracker

## 1. Test Environment

- **Operating System:** Windows 11
- **Python Interpreter:** `C:\Student_Assignment_Tracker\.venv\Scripts\python.exe` (Python 3.11.16)
- **Framework & Libraries:** Flask 3.1.3, python-dotenv 1.2.4, pytest 9.2.0
- **Database Engine:** SQLite (`sqlite3`, `PRAGMA foreign_keys = ON`)
- **Execution Mode:** Localhost (`http://127.0.0.1:5000`)

---

## 2. Testing Approach

1. **Automated Test Suite (`pytest`):** Each test runs against an isolated temporary SQLite database (`tmp_path / "test_assignments.db"`) via `tests/conftest.py`, ensuring the demonstration database (`instance/assignments.db`) is never modified by automated tests.
2. **Live End-to-End HTTP Verification:** Started `.venv\Scripts\python.exe app.py` on `http://127.0.0.1:5000`, seeded `instance/assignments.db` with `seed_demo.py`, verified all routes (`/` redirect, `/register`, `/login`, `/dashboard`, `/subjects`, `/assignments`, `/deadlines`) using real HTTP requests with cookies and CSRF tokens, and verified data persistence across a full server stop and restart.

---

## 3. Automated Test Results (`pytest`)

Command executed:

```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -v
```

Actual result: **19 passed in 12.36s** (0 failed, 0 skipped).

| Test File | Test Function | Status |
|---|---|---|
| `tests/test_auth.py` | `test_register_success` | PASSED |
| `tests/test_auth.py` | `test_register_duplicate_email_rejected_case_insensitive` | PASSED |
| `tests/test_auth.py` | `test_register_weak_password_and_mismatch_rejected` | PASSED |
| `tests/test_auth.py` | `test_login_wrong_password_rejected_with_generic_message` | PASSED |
| `tests/test_auth.py` | `test_protected_routes_redirect_when_logged_out` | PASSED |
| `tests/test_auth.py` | `test_login_ignores_external_next_parameter` | PASSED |
| `tests/test_auth.py` | `test_logout_clears_session` | PASSED |
| `tests/test_auth.py` | `test_csrf_missing_and_invalid_rejected` | PASSED |
| `tests/test_subjects.py` | `test_add_edit_delete_subject` | PASSED |
| `tests/test_subjects.py` | `test_duplicate_subject_rejected_case_insensitive` | PASSED |
| `tests/test_subjects.py` | `test_subject_validation_rejects_empty_and_overlong_name` | PASSED |
| `tests/test_subjects.py` | `test_delete_subject_with_assignments_is_blocked` | PASSED |
| `tests/test_subjects.py` | `test_subject_ownership_isolation` | PASSED |
| `tests/test_assignments.py` | `test_assignment_crud_and_quick_status` | PASSED |
| `tests/test_assignments.py` | `test_assignment_validation_rejects_invalid_inputs` | PASSED |
| `tests/test_assignments.py` | `test_assignment_ownership_isolation` | PASSED |
| `tests/test_assignments.py` | `test_overdue_logic_dashboard_and_deadlines` | PASSED |
| `tests/test_assignments.py` | `test_search_like_escaping_and_combined_filters` | PASSED |
| `tests/test_assignments.py` | `test_persistence_across_reopening_database` | PASSED |

---

## 4. Manual & Live HTTP Test Cases

Verified against the running Flask server at `http://127.0.0.1:5000`:

| ID | Test Case | Expected Result | Actual Result |
|---|---|---|---|
| **TC-01** | Register student | Account created and redirected to login | **Passed** — Account created (`Registration successful! Please log in.`). |
| **TC-02** | Register duplicate email | Registration rejected | **Passed** — Rejected with `"An account with this email already exists."`. |
| **TC-03** | Login with wrong password | Login rejected with generic error | **Passed** — Rejected with `"Invalid email or password."`. |
| **TC-04** | Add subject | Subject saved and displayed | **Passed** — Subject saved (`Subject added successfully.`) and listed on `/subjects`. |
| **TC-05** | Add assignment | Assignment saved and listed | **Passed** — Assignment saved (`Assignment added successfully.`) and listed on `/assignments`. |
| **TC-06** | Edit assignment | Updated details displayed | **Passed** — Updated title, description, priority, and date displayed (`Assignment updated successfully.`). |
| **TC-07** | Delete assignment | Assignment removed | **Passed** — Assignment deleted (`Assignment deleted.`). |
| **TC-08** | Mark assignment completed | Status updated to `Completed` | **Passed** — Quick status update persisted (`Assignment marked as Completed.`). |
| **TC-09** | View overdue assignment | Overdue indicator displayed | **Passed** — Past-due incomplete assignment appeared in `/deadlines` Overdue section with `days overdue`. |
| **TC-10** | Search assignment | Matching results displayed | **Passed** — `/assignments?q=Edited` returned matching assignment. |
| **TC-11** | Access another student's record | Access denied (HTTP 404) | **Passed** — Accessing `demo@example.com` assignment edit URL returned HTTP `404`. |
| **TC-12** | Restart application | Existing data remains | **Passed** — After stopping and restarting `app.py`, saved assignment data remained accessible on `/assignments`. |
