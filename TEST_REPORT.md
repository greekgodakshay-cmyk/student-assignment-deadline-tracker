# Test Report — Student Assignment & Deadline Tracker V3.0 Flagship Enterprise

**Date**: 2027-01-02  
**Python**: 3.11.16 (`.venv`)  
**Result**: **80 passed, 0 failed, 0 skipped** (`pytest tests -v`)  
**Waitress Concurrent Probe**: **20 / 20 HTTP requests succeeded in 0.214s** (`X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`)

---

## Automated Test Groups Verified

| Group | Tests | Status | Notes |
|-------|-------|--------|-------|
| Legacy Auth & CSRF (`test_auth.py`) | 8 | PASSED | Registration, duplicates, weak password, generic errors, logout, CSRF |
| Legacy Subjects (`test_subjects.py`) | 5 | PASSED | CRUD, case-insensitive duplicates, restrict delete, isolation |
| Legacy Assignments (`test_assignments.py`) | 6 | PASSED | CRUD, filters, LIKE escaping, overdue logic, isolation, persistence |
| Legacy Security & Web (`test_security_and_web.py`) | 5 | PASSED | Routes, status codes, FK enforcement, SQLi defense, cookies, Argon2id/scrypt |
| Legacy Upgrades (`test_upgrades.py`) | 12 | PASSED | Migration safety, Radar, notifications, calendar, subtasks, attachments, PDF, focus timer, recurring, workload |
| V2.0 Email Policy (`test_v2_complete.py`) | 21 | PASSED | 13 rejected (`.in`, `.gov`, `.ac.in`, `.co.in`, malformed, spaces, `..`); 8 allowed incl. `inside.com` |
| V2.0 Auth, Security & Sessions (`test_v2_complete.py`) | 7 | PASSED | Client `role=ADMIN` ignored, Argon2id hash, transparent legacy `scrypt` upgrade, grandfathered `.in` login, duplicate USN, instant session revocation on disable, brute-force 429 lockout, rate limiter, CSP/security headers |
| V2.0 E2E Workflow & Isolation (`test_v2_complete.py`) | 1 | PASSED | Mentor subject/enroll/publish → Student progress guard, PDF v1 + DOCX v2 submission → Student B blocked (`403`) → Student blocked from `/admin` (`403`) → Mentor evaluate + CSV export → Budget privacy (`403` for Mentor & Student B) |
| V2.0 File Security (`test_v2_complete.py`) | 1 | PASSED | Accepts PDF/DOCX/TXT; rejects disguised `MZ` EXE, macro-enabled DOCX (`vbaProject.bin`), `.docm`, `.exe`, oversized files |
| V2.0 Budget Paise Math & CSV Safety (`test_v2_complete.py`) | 1 | PASSED | Exact `0.10 + 0.20 == 30` paise, INR Indian grouping formatting, formula injection prefixing |
| V2.0 Concurrency under Load (`test_v2_complete.py`) | 1 | PASSED | 20 concurrent threads writing to SQLite WAL + `busy_timeout=10000` with zero lock errors |
| V2.1 Enterprise Suite (`test_enterprise.py`) | 6 | PASSED | `/healthz` & `/readyz`, `X-Request-ID`/`X-Response-Time-Ms`, unconditional `session_version`, zip-bomb ratio guard, backup creation/integrity/download/RBAC/pruning, batch summary parity, bulk student CSV import/export, submissions CSV & bulk evaluation, grading stats, `.ics` export, submission receipt isolation, legacy convert validation |
| V2.2 Hard Mode & Attack Suite (`test_hard_mode.py`) | 4 | PASSED | PDF `/Launch` exploit rejected, hardening headers, failed-login audit (no password leak), API v1 RBAC & GDPR export, weighted rubrics auto-sum + receipt breakdown, private Q&A isolation + XSS escape, extension request per-student deadline override (verified lateness!), two-way messaging, Academic Risk Index, savings goals integer paise + overdraft/IDOR/Mentor 403, SQLi & CSRF attacks |
| V3.0 Flagship Suite (`test_v3_flagship.py`) | 2 | PASSED | Grade scale/CGPA accuracy, XML entity-expansion bomb defense, institutional settings & notice banner, Command Palette role isolation & LIKE escaping, SHA-256 exact match + Jaccard similarity report, Gradebook Matrix + CSV export, Kanban board, printable Transcript & achievement badges, idempotent recurring bills + 6-month cashflow + IDOR/Mentor 403 |

## Real Database Migration Verification
- Backup saved **before** modifying the active DB at: `%USERPROFILE%\OneDrive\Documents\Student_Assignment_Tracker_BACKUP_v1`
- Dry-run migration executed twice on a disposable copy confirming idempotency.
- Active `instance/assignments.db` migrated cleanly:
  - `users`: 3 → 3 (password hashes SHA-256 fingerprint verified identical)
  - `subjects`: 9 → 9
  - `assignments`: 15 → 15
  - `notifications`: 11 → 11
  - `activity_logs`: 5 → 5
  - Sole `ADMIN`: `id=3` (`akshay aravind RV`, `akshayaravind.rv@gmail.com`)
  - Other accounts preserved as `STUDENT` (`id=1` Demo Student, `id=4` aman — legacy `.in` domain grandfathered)

## Known Limitations / Not Run
- Real credential login for Akshay's existing password was **not** run because plaintext password is not stored/available; instead, hash preservation was verified cryptographically (exact match before/after migration) and transparent `scrypt` → `Argon2id` upgrade-on-login was verified with a disposable controlled test account.
- Automated Playwright visual viewport screenshots (`360px`, `768px`, `1366px`, `1920px`) were not executed in this turn; responsive CSS breakpoints (`400px`, `640px`, `680px`, `1080px`, `1100px`) are implemented in `style.css` and `v2.css`.
- For production internet deployment beyond localhost/LAN, place behind HTTPS reverse proxy and replace in-memory rate limiter with Redis.
