"""Comprehensive V2.0 test suite: Auth, Email Policy, Argon2id Upgrade, RBAC,
Data Isolation, Mentor Workflow, Student Workflow, File Security, Personal Budget
(integer paise), CSV Formula Safety, Rate Limiting, and Concurrency under Load.
"""

from __future__ import annotations

import io
import sqlite3
import threading
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

import database
from security import (
    ARGON2_AVAILABLE,
    SlidingWindowRateLimiter,
    csv_safe_cell,
    hash_password,
    validate_document_upload,
    validate_registration_email,
    verify_password,
)
from tests.conftest import extract_csrf, login_user, register_user
from v2_services import format_inr, parse_rupees_to_paise


def _make_minimal_pdf(text: str = "Hello V2") -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<<>>endobj\n"
        + f"% {text}\n".encode("ascii")
        + b"trailer<<>>\n%%EOF\n"
    )


def _make_minimal_docx(include_macro: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "<w:document><w:body><w:p/></w:body></w:document>")
        if include_macro:
            zf.writestr("word/vbaProject.bin", b"fake-macro-payload")
    return buf.getvalue()


def _promote_temp_admin(app, email: str = "mentor@example.com", password: str = "MentorPass@123"):
    """Create a disposable ADMIN user ONLY inside isolated pytest temp DB."""
    conn = database.get_connection(app.config["DATABASE_PATH"])
    try:
        conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, is_active, session_version)
            VALUES ('Test Mentor', ?, ?, 'ADMIN', 1, 1)
            """,
            (email, hash_password(password)),
        )
        conn.commit()
    finally:
        conn.close()
    return email, password


# ---------------------------------------------------------------------------
# GROUP A: Authentication, Email Policy, Argon2id Upgrade & Session Security
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_email",
    [
        "student@gmail.in",
        "student@college.ac.in",
        "student@department.gov",
        "student@government.gov.in",
        "student@company.co.in",
        "STUDENT@GMAIL.IN",
        "student@gmail",
        "student@@gmail.com",
        "studentgmail.com",
        "@student.com",
        "student@.com",
        "stu dent@gmail.com",
        "stu..dent@gmail.com",
    ],
)
def test_email_policy_rejects_blocked_and_malformed(bad_email):
    ok, _, err = validate_registration_email(bad_email)
    assert not ok, f"Expected rejection for {bad_email}"
    assert err


@pytest.mark.parametrize(
    "good_email",
    [
        "student@gmail.com",
        "student@outlook.com",
        "student@yahoo.com",
        "student@university.edu",
        "student@example.org",
        "student@example.net",
        "student@inside.com",
        "student@linkedin.com",
    ],
)
def test_email_policy_allows_valid_domains_including_inside(good_email):
    ok, norm, err = validate_registration_email(good_email)
    assert ok, f"Expected acceptance for {good_email}, got: {err}"
    assert norm == good_email.lower()


def test_public_registration_ignores_client_role_and_hashes_argon2(app, client):
    resp = client.get("/register")
    token = extract_csrf(resp.get_data(as_text=True))
    res = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Evil Student",
            "usn": "1RV23CS999",
            "email": "evil@gmail.com",
            "department": "CSE",
            "semester": "5",
            "section": "A",
            "role": "ADMIN",  # Attempt privilege escalation!
            "password": "StrongPassword!1",
            "confirm_password": "StrongPassword!1",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    conn = database.get_connection(app.config["DATABASE_PATH"])
    row = conn.execute("SELECT role, password_hash, usn FROM users WHERE email = 'evil@gmail.com'").fetchone()
    conn.close()
    assert row["role"] == "STUDENT"
    assert row["usn"] == "1RV23CS999"
    if ARGON2_AVAILABLE:
        assert row["password_hash"].startswith("$argon2id$")


def test_legacy_scrypt_hash_preserved_and_transparently_upgraded_on_login(app, client):
    # Seed a legacy .in user with Werkzeug scrypt hash (simulating aman@gmail.in / Akshay)
    conn = database.get_connection(app.config["DATABASE_PATH"])
    legacy_hash = generate_password_hash("LegacyPass@123", method="scrypt")
    conn.execute(
        "INSERT INTO users (name, email, password_hash, role, is_active, session_version) VALUES ('Legacy User', 'legacy@gmail.in', ?, 'STUDENT', 1, 1)",
        (legacy_hash,),
    )
    conn.commit()
    conn.close()

    # Legacy .in domain is grandfathered on LOGIN
    token = login_user(client, "legacy@gmail.in", "LegacyPass@123")
    assert token

    conn = database.get_connection(app.config["DATABASE_PATH"])
    row = conn.execute("SELECT password_hash FROM users WHERE email = 'legacy@gmail.in'").fetchone()
    conn.close()
    if ARGON2_AVAILABLE:
        assert row["password_hash"].startswith("$argon2id$")
    ok, _ = verify_password(row["password_hash"], "LegacyPass@123")
    assert ok


def test_duplicate_usn_rejected_on_register(client):
    r1 = client.get("/register")
    t1 = extract_csrf(r1.get_data(as_text=True))
    client.post(
        "/register",
        data={"csrf_token": t1, "name": "One", "usn": "1RV23CS010", "email": "one@gmail.com", "password": "Password@1", "confirm_password": "Password@1"},
    )
    r2 = client.get("/register")
    t2 = extract_csrf(r2.get_data(as_text=True))
    res = client.post(
        "/register",
        data={"csrf_token": t2, "name": "Two", "usn": "1rv23cs010", "email": "two@gmail.com", "password": "Password@1", "confirm_password": "Password@1"},
    )
    assert "USN / Student ID already exists" in res.get_data(as_text=True)


def test_disabled_student_immediately_loses_session(app):
    mentor_email, mentor_pw = _promote_temp_admin(app)
    s_client = app.test_client()
    register_user(s_client, "Temp Student", "tempst@gmail.com", "Password@123")
    login_user(s_client, "tempst@gmail.com", "Password@123")
    assert s_client.get("/dashboard").status_code == 200

    # Mentor disables student
    m_client = app.test_client()
    m_csrf = login_user(m_client, mentor_email, mentor_pw)
    conn = database.get_connection(app.config["DATABASE_PATH"])
    sid = conn.execute("SELECT id FROM users WHERE email = 'tempst@gmail.com'").fetchone()["id"]
    conn.close()
    m_client.post(f"/admin/students/{sid}/toggle-status", data={"csrf_token": m_csrf})

    # Student's existing session cookie MUST immediately fail
    res = s_client.get("/dashboard", follow_redirects=False)
    assert res.status_code == 302
    assert "/login" in res.headers["Location"]


def test_rate_limiter_enforces_limit():
    rl = SlidingWindowRateLimiter()
    for _ in range(3):
        ok, _ = rl.allow("k1", 3, 60)
        assert ok
    ok, retry = rl.allow("k1", 3, 60)
    assert not ok
    assert retry >= 1


def test_security_headers_present(client):
    res = client.get("/login")
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert "default-src 'self'" in res.headers.get("Content-Security-Policy", "")
    assert "no-store" in res.headers.get("Cache-Control", "")


def test_brute_force_lockout_after_five_failures(app, client):
    register_user(client, "Lock Test", "lock@gmail.com", "ValidPass@123")
    for _ in range(5):
        r = client.get("/login")
        tok = extract_csrf(r.get_data(as_text=True))
        client.post("/login", data={"csrf_token": tok, "email": "lock@gmail.com", "password": "WrongPassword!"})
    r = client.get("/login")
    tok = extract_csrf(r.get_data(as_text=True))
    res = client.post("/login", data={"csrf_token": tok, "email": "lock@gmail.com", "password": "ValidPass@123"})
    assert res.status_code == 429
    assert "locked" in res.get_data(as_text=True).lower()


# ---------------------------------------------------------------------------
# GROUP B, C, D: Full End-to-End Academic Flow & Strict RBAC/Data Isolation
# ---------------------------------------------------------------------------

def test_full_end_to_end_institutional_workflow_and_isolation(app):
    mentor_email, mentor_pw = _promote_temp_admin(app)
    m_client = app.test_client()
    m_csrf = login_user(m_client, mentor_email, mentor_pw)

    # 1. Mentor dashboard loads
    assert m_client.get("/admin").status_code == 200

    # 2. Register two students A & B
    sa_client = app.test_client()
    sb_client = app.test_client()
    register_user(sa_client, "Student Alpha", "alpha@gmail.com", "AlphaPass@1")
    register_user(sb_client, "Student Beta", "beta@gmail.com", "BetaPass@1")
    sa_csrf = login_user(sa_client, "alpha@gmail.com", "AlphaPass@1")
    sb_csrf = login_user(sb_client, "beta@gmail.com", "BetaPass@1")

    # 3. Mentor creates official subject & enrolls both students
    m_client.post(
        "/admin/subjects/create",
        data={"csrf_token": m_csrf, "name": "Software Engineering", "code": "BCS501", "semester": "5", "department": "CSE"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    subj_id = conn.execute("SELECT id FROM academic_subjects WHERE code = 'BCS501'").fetchone()["id"]
    conn.close()

    m_client.post(f"/admin/subjects/{subj_id}/enroll", data={"csrf_token": m_csrf, "target_mode": "all"})

    # 4. Mentor publishes an official assignment
    due_str = (date.today() + timedelta(days=5)).isoformat()
    m_client.post(
        "/admin/assignments/create",
        data={
            "csrf_token": m_csrf,
            "title": "Architecture Design Doc",
            "subject_id": str(subj_id),
            "description": "Design V2.0 architecture.",
            "deadline_date": due_str,
            "deadline_time": "23:59",
            "max_marks": "50",
            "allow_late": "1",
            "allow_resubmission": "1",
            "target_mode": "enrolled",
            "action": "publish",
        },
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    aid = conn.execute("SELECT id FROM official_assignments WHERE title = 'Architecture Design Doc'").fetchone()["id"]
    conn.close()

    # 5. Student A marks In Progress; trying to mark Completed directly is rejected
    sa_client.post(f"/my-assignments/{aid}/progress", data={"csrf_token": sa_csrf, "progress_status": "In Progress"})
    bad_prog = sa_client.post(f"/my-assignments/{aid}/progress", data={"csrf_token": sa_csrf, "progress_status": "Completed"}, follow_redirects=True)
    assert "only mark unsubmitted official work" in bad_prog.get_data(as_text=True).lower()

    # 6. Student A submits v1 PDF and resubmits v2 DOCX
    r_sub1 = sa_client.post(
        f"/my-assignments/{aid}/submit",
        data={
            "csrf_token": sa_csrf,
            "document": (io.BytesIO(_make_minimal_pdf("v1")), "design_v1.pdf"),
            "student_remarks": "Initial draft",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "v1 received" in r_sub1.get_data(as_text=True).lower()

    r_sub2 = sa_client.post(
        f"/my-assignments/{aid}/submit",
        data={
            "csrf_token": sa_csrf,
            "document": (io.BytesIO(_make_minimal_docx()), "design_v2.docx"),
            "student_remarks": "Final version",
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "v2 received" in r_sub2.get_data(as_text=True).lower()

    conn = database.get_connection(app.config["DATABASE_PATH"])
    sub_id = conn.execute("SELECT id FROM submissions WHERE assignment_id = ? AND version_number = 2", (aid,)).fetchone()["id"]
    conn.close()

    # 7. Student B CANNOT download Student A's submission (403!)
    assert sb_client.get(f"/submissions/{sub_id}/download").status_code == 403

    # 8. Students CANNOT access Mentor routes (403!)
    assert sa_client.get("/admin").status_code == 403
    assert sa_client.get("/admin/students").status_code == 403
    assert sa_client.get("/admin/subjects").status_code == 403

    # 9. Mentor downloads submission & evaluates it with marks & feedback
    dl = m_client.get(f"/admin/submissions/{sub_id}/download")
    assert dl.status_code == 200
    assert dl.data[:2] == b"PK"

    m_client.post(
        f"/admin/submissions/{sub_id}/evaluate",
        data={"csrf_token": m_csrf, "evaluation_status": "Evaluated", "marks": "46", "feedback": "Excellent architecture!"},
        follow_redirects=True,
    )

    # 10. Student A sees marks and feedback
    detail_html = sa_client.get(f"/my-assignments/{aid}").get_data(as_text=True)
    assert "46" in detail_html
    assert "Excellent architecture!" in detail_html

    # 11. Mentor exports CSV report safely
    csv_resp = m_client.get(f"/admin/assignments/{aid}/export-csv")
    assert csv_resp.status_code == 200
    assert "Student Alpha" in csv_resp.get_data(as_text=True)

    # 12. Personal Budget STRICT PRIVACY: Student A creates expense; Mentor & Student B get 403!
    sa_client.post(
        "/budget/transactions/add",
        data={"csrf_token": sa_csrf, "tx_type": "expense", "category": "Food", "amount": "150.50", "tx_date": date.today().isoformat(), "note": "Lunch"},
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    tx_id = conn.execute("SELECT id FROM financial_transactions LIMIT 1").fetchone()["id"]
    conn.close()

    assert m_client.get("/budget").status_code == 403
    assert m_client.get("/budget/export-csv").status_code == 403
    assert sb_client.post(f"/budget/transactions/{tx_id}/delete", data={"csrf_token": sb_csrf}).status_code == 403
    # Ensure Mentor dashboard NEVER contains Student A's financial note
    assert "Lunch" not in m_client.get("/admin").get_data(as_text=True)


# ---------------------------------------------------------------------------
# GROUP E: File Upload Security Validation
# ---------------------------------------------------------------------------

def test_file_upload_security_checks():
    allowed = frozenset({"pdf", "docx", "txt", "pptx", "xlsx"})
    max_b = 20 * 1024 * 1024

    assert validate_document_upload("report.pdf", _make_minimal_pdf(), allowed, max_b)[0] is True
    assert validate_document_upload("notes.docx", _make_minimal_docx(), allowed, max_b)[0] is True
    assert validate_document_upload("readme.txt", b"Simple plain text.", allowed, max_b)[0] is True

    # Disguised executable rejected
    assert validate_document_upload("fake.pdf", b"MZ\x90\x00binary-exe", allowed, max_b)[0] is False
    # Macro-enabled DOCX rejected
    assert validate_document_upload("macro.docx", _make_minimal_docx(include_macro=True), allowed, max_b)[0] is False
    assert validate_document_upload("evil.docm", _make_minimal_docx(), allowed, max_b)[0] is False
    # Executable extension rejected
    assert validate_document_upload("virus.exe", b"anything", allowed, max_b)[0] is False
    # Oversized rejected
    assert validate_document_upload("huge.txt", b"a" * (max_b + 10), allowed, max_b)[0] is False


# ---------------------------------------------------------------------------
# GROUP F: Personal Budget Integer Paise Accuracy & CSV Formula Injection
# ---------------------------------------------------------------------------

def test_integer_paise_math_and_csv_safety():
    e1, p1 = parse_rupees_to_paise("0.10")
    e2, p2 = parse_rupees_to_paise("0.20")
    assert not e1 and not e2
    assert p1 + p2 == 30  # Exact integer paise — zero float drift!
    assert format_inr(12345678) == "₹1,23,456.78"
    assert format_inr(10000) == "₹100"

    assert csv_safe_cell("=CMD|' /C calc'!A0").startswith("'")
    assert csv_safe_cell("+1+1").startswith("'")
    assert csv_safe_cell("-5").startswith("'")
    assert csv_safe_cell("@SUM(A1)").startswith("'")
    assert csv_safe_cell("Normal Text") == "Normal Text"


# ---------------------------------------------------------------------------
# GROUP G: Concurrency / Traffic Resilience (SQLite WAL + busy_timeout)
# ---------------------------------------------------------------------------

def test_concurrent_sqlite_writes_under_traffic(app):
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            conn = database.get_connection(app.config["DATABASE_PATH"])
            try:
                conn.execute(
                    "INSERT INTO users (name, email, password_hash, role, is_active, session_version) VALUES (?, ?, ?, 'STUDENT', 1, 1)",
                    (f"Concurrent {idx}", f"c{idx}@gmail.com", "placeholder-not-login"),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert not errors, f"Concurrency errors under load: {errors}"
    conn = database.get_connection(app.config["DATABASE_PATH"])
    count = conn.execute("SELECT COUNT(*) FROM users WHERE email LIKE 'c%@gmail.com'").fetchone()[0]
    conn.close()
    assert count == 20
