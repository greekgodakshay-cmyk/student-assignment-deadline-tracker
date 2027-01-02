"""Hard Mode V2.2 feature & adversarial security attack test suite.

Covers:
- Weighted grading rubrics, auto-sum scoring, bounds checks, and receipt breakdown
- Assignment Q&A private vs class thread isolation & XSS escaping
- Two-way academic messaging (Student <-> Mentor)
- Extension requests with per-student custom deadline overrides (verified on lateness!)
- Academic Risk Index determinism & At-Risk Radar
- Personal Budget Savings Goals (exact integer paise, overdraft guard, Mentor/IDOR 403)
- GDPR/Data Portability JSON export (no credential leaks, owner-scoped)
- Read-only API v1 JSON RBAC (401/403/200)
- Adversarial PDF /Launch attack, failed-login audit trail (no password leak),
  new hardening headers, SQLi payloads, and CSRF enforcement
"""

from __future__ import annotations

import io
from datetime import date, timedelta

import database
from security import hash_password, validate_document_upload
from tests.conftest import login_user, register_user
from v2_services import compute_student_risk_profile


def _pdf(label: str = "HardMode") -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<<>>endobj\n"
        + f"% {label}\n".encode("ascii")
        + b"trailer<<>>\n%%EOF\n"
    )


def _create_admin(app, email: str = "director@example.com", password: str = "Director@123"):
    conn = database.get_connection(app.config["DATABASE_PATH"])
    try:
        conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, is_active, session_version)
            VALUES ('Director Mentor', ?, ?, 'ADMIN', 1, 1)
            """,
            (email, hash_password(password)),
        )
        conn.commit()
    finally:
        conn.close()
    return email, password


def test_pdf_launch_exploit_and_hardening_headers(client):
    evil_pdf = b"%PDF-1.4\n1 0 obj << /Type /Action /S /Launch /Win << /F (cmd.exe) >> >> endobj\n%%EOF\n"
    ok, _, err = validate_document_upload("exploit.pdf", evil_pdf, frozenset({"pdf"}), 5 * 1024 * 1024)
    assert not ok
    assert "/launch" in err.lower()

    resp = client.get("/login")
    assert resp.headers.get("Cross-Origin-Resource-Policy") == "same-origin"
    assert resp.headers.get("X-Permitted-Cross-Domain-Policies") == "none"


def test_failed_login_audit_never_leaks_password(app):
    c = app.test_client()
    register_user(c, "Audit Target", "target@example.com", "CorrectPass@123")
    secret_attempt = "SuperSecretWrongPass!999"
    resp = c.get("/login")
    from tests.conftest import extract_csrf
    token = extract_csrf(resp.get_data(as_text=True))
    c.post("/login", data={"csrf_token": token, "email": "target@example.com", "password": secret_attempt})

    conn = database.get_connection(app.config["DATABASE_PATH"])
    rows = conn.execute("SELECT action, summary FROM audit_logs WHERE action = 'login_failed'").fetchall()
    conn.close()
    assert len(rows) == 1
    assert secret_attempt not in rows[0]["summary"]


def test_api_v1_rbac_and_data_portability(app):
    # Unauthenticated -> 401
    anon = app.test_client()
    assert anon.get("/api/v1/student/summary").status_code == 401
    assert anon.get("/api/v1/admin/overview").status_code == 401

    email, pw = _create_admin(app)
    ac = app.test_client()
    login_user(ac, email, pw)

    sc = app.test_client()
    register_user(sc, "Port Student", "port@example.com", "Password@123")
    login_user(sc, "port@example.com", "Password@123")

    # Cross-role -> 403
    assert sc.get("/api/v1/admin/overview").status_code == 403
    assert ac.get("/api/v1/student/summary").status_code == 403
    assert ac.get("/profile/export-data").status_code == 403

    # Right role -> 200
    s_api = sc.get("/api/v1/student/summary")
    assert s_api.status_code == 200
    assert s_api.get_json()["version"] == "3.0.0"

    a_api = ac.get("/api/v1/admin/overview")
    assert a_api.status_code == 200
    assert "cards" in a_api.get_json()

    # GDPR export excludes password_hash & session_version
    exp = sc.get("/profile/export-data")
    assert exp.status_code == 200
    payload = exp.get_data(as_text=True)
    assert "password_hash" not in payload
    assert "session_version" not in payload
    assert "port@example.com" in payload


def test_full_hard_mode_rubrics_qa_extensions_messages_goals_and_attacks(app):
    email, pw = _create_admin(app)
    ac = app.test_client()
    atoken = login_user(ac, email, pw)

    sc1 = app.test_client()
    register_user(sc1, "Ananya Verma", "ananya@example.com", "Password@123")
    stoken1 = login_user(sc1, "ananya@example.com", "Password@123")

    sc2 = app.test_client()
    register_user(sc2, "Vikram Nair", "vikram@example.com", "Password@123")
    stoken2 = login_user(sc2, "vikram@example.com", "Password@123")

    # Create subject & enroll both students
    ac.post(
        "/admin/subjects/create",
        data={"csrf_token": atoken, "name": "Compiler Design", "code": "CD601", "enroll_now": "1", "target_mode": "all"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    sid = int(conn.execute("SELECT id FROM academic_subjects WHERE code = 'CD601'").fetchone()["id"])
    conn.close()

    # Publish an assignment whose class deadline is ALREADY PAST (yesterday)
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    next_week = (date.today() + timedelta(days=7)).isoformat()
    ac.post(
        "/admin/assignments/create",
        data={
            "csrf_token": atoken,
            "title": "LR Parser Lab",
            "subject_id": str(sid),
            "description": "Build shift-reduce parser",
            "deadline_date": yesterday,
            "deadline_time": "23:59",
            "max_marks": "100",
            "allow_late": "1",
            "allow_resubmission": "1",
            "action": "publish",
            "target_mode": "enrolled",
        },
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    aid = int(conn.execute("SELECT id FROM official_assignments WHERE title = 'LR Parser Lab'").fetchone()["id"])
    conn.close()

    # 1. Weighted Grading Rubrics (+ SQLi string safety)
    ac.post(
        f"/admin/assignments/{aid}/rubric/add",
        data={"csrf_token": atoken, "criterion_name": "Parser Logic ' OR 1=1--", "max_points": "60", "description": "Correct shift/reduce"},
        follow_redirects=True,
    )
    ac.post(
        f"/admin/assignments/{aid}/rubric/add",
        data={"csrf_token": atoken, "criterion_name": "Report & Tests", "max_points": "40", "description": "Clear test cases"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    rbs = conn.execute("SELECT id FROM assignment_rubrics WHERE assignment_id = ? ORDER BY sort_order ASC", (aid,)).fetchall()
    assert len(rbs) == 2
    rb1, rb2 = int(rbs[0]["id"]), int(rbs[1]["id"])
    conn.close()

    # CSRF attack check on new mutating endpoint
    assert sc1.post(f"/my-assignments/{aid}/comments", data={"body": "no csrf"}).status_code == 400
    assert sc1.post(f"/my-assignments/{aid}/request-extension", data={"requested_date": next_week, "reason": "Medical rest needed"}).status_code == 400

    # 2. Q&A Thread Isolation + XSS Escaping
    sc1.post(
        f"/my-assignments/{aid}/comments",
        data={"csrf_token": stoken1, "body": "PRIVATE_ANANYA_SECRET <script>alert(1)</script>", "is_private": "1"},
        follow_redirects=True,
    )
    sc1.post(
        f"/my-assignments/{aid}/comments",
        data={"csrf_token": stoken1, "body": "PUBLIC_CLASS_QUESTION"},
        follow_redirects=True,
    )

    page1 = sc1.get(f"/my-assignments/{aid}").get_data(as_text=True)
    assert "PRIVATE_ANANYA_SECRET" in page1
    assert "<script>alert(1)</script>" not in page1  # Jinja autoescaped!
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page1
    assert "PUBLIC_CLASS_QUESTION" in page1

    page2 = sc2.get(f"/my-assignments/{aid}").get_data(as_text=True)
    assert "PRIVATE_ANANYA_SECRET" not in page2, "Student B must NEVER read Student A's private question!"
    assert "PUBLIC_CLASS_QUESTION" in page2

    # 3. Extension Request with Per-Student Custom Deadline Override!
    sc1.post(
        f"/my-assignments/{aid}/request-extension",
        data={"csrf_token": stoken1, "requested_date": next_week, "requested_time": "23:59", "reason": "Recovering from fever, doctor note ready."},
        follow_redirects=True,
    )
    # Duplicate pending request blocked
    dup = sc1.post(
        f"/my-assignments/{aid}/request-extension",
        data={"csrf_token": stoken1, "requested_date": next_week, "reason": "Second request should fail"},
        follow_redirects=True,
    )
    assert b"already have a pending extension request" in dup.data

    conn = database.get_connection(app.config["DATABASE_PATH"])
    ext_id = int(conn.execute("SELECT id FROM extension_requests WHERE assignment_id = ?", (aid,)).fetchone()["id"])
    conn.close()

    # Mentor approves ONLY Ananya's extension
    ac.post(
        f"/admin/extensions/{ext_id}/decide",
        data={"csrf_token": atoken, "decision": "Approved", "granted_date": next_week, "granted_time": "23:59", "mentor_note": "Get well soon!"},
        follow_redirects=True,
    )

    # Both students submit NOW: Ananya must be ON TIME (is_late=0); Vikram must be LATE (is_late=1)!
    sc1.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken1, "document": (io.BytesIO(_pdf("Ananya parser")), "ananya.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    sc2.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken2, "document": (io.BytesIO(_pdf("Vikram parser")), "vikram.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    u1_id = int(conn.execute("SELECT id FROM users WHERE email = 'ananya@example.com'").fetchone()["id"])
    u2_id = int(conn.execute("SELECT id FROM users WHERE email = 'vikram@example.com'").fetchone()["id"])
    sub1 = conn.execute("SELECT id, is_late FROM submissions WHERE assignment_id = ? AND student_id = ?", (aid, u1_id)).fetchone()
    sub2 = conn.execute("SELECT id, is_late FROM submissions WHERE assignment_id = ? AND student_id = ?", (aid, u2_id)).fetchone()
    conn.close()
    assert int(sub1["is_late"]) == 0, "Approved extension must make Ananya's submission on time"
    assert int(sub2["is_late"]) == 1, "Unapproved Vikram must remain late on original deadline"

    # 4. Rubric Criterion Auto-Sum Evaluation + Receipt Breakdown
    # Out-of-bounds score rejected (>60)
    bad_ev = ac.post(
        f"/admin/submissions/{sub1['id']}/evaluate",
        data={"csrf_token": atoken, "evaluation_status": "Evaluated", f"rubric_score_{rb1}": "99", f"rubric_score_{rb2}": "30"},
        follow_redirects=True,
    )
    assert b"between 0 and 60" in bad_ev.data

    # Valid rubric scores: 54 + 34 = 88 auto-summed!
    ac.post(
        f"/admin/submissions/{sub1['id']}/evaluate",
        data={
            "csrf_token": atoken,
            "evaluation_status": "Evaluated",
            f"rubric_score_{rb1}": "54",
            f"rubric_score_{rb2}": "34",
            "feedback": "Clean LR table",
        },
        follow_redirects=True,
    )
    rec = sc1.get(f"/submissions/{sub1['id']}/receipt").get_data(as_text=True)
    assert "88.0 / 100.0" in rec
    assert "Parser Logic" in rec

    # 5. Two-Way Direct Messaging (Student -> Mentor -> Student)
    sc1.post(
        "/announcements/reply",
        data={"csrf_token": stoken1, "subject": "Thank you", "body": "Appreciate the extension!"},
        follow_redirects=True,
    )
    inbox_html = ac.get("/admin/messages").get_data(as_text=True)
    assert "Appreciate the extension!" in inbox_html

    ac.post(
        "/admin/messages/reply",
        data={"csrf_token": atoken, "recipient_id": str(u1_id), "subject": "Re: Thank you", "body": "You are welcome!"},
        follow_redirects=True,
    )
    assert "You are welcome!" in sc1.get("/announcements").get_data(as_text=True)

    # 6. At-Risk Early Warning Engine & Mentor Analytics Radar
    analytics_html = ac.get("/admin/analytics").get_data(as_text=True)
    assert "At-Risk Early Warning Radar" in analytics_html
    det_html = ac.get(f"/admin/students/{u2_id}").get_data(as_text=True)
    assert "Academic Risk Profile" in det_html

    rp = compute_student_risk_profile({"total_assigned": 5, "overdue": 3, "completion_pct": 20.0, "late_pct": 60.0, "avg_marks_pct": 42.0, "returned_revision": 1})
    assert rp["tier"] == "Critical"
    assert rp["score"] >= 65

    # 7. Personal Budget Savings Goals (integer paise + overdraft guard + Mentor/IDOR 403!)
    assert ac.post("/budget/goals/add", data={"csrf_token": atoken, "title": "Hack", "target_amount": "100"}).status_code == 403

    sc1.post(
        "/budget/goals/add",
        data={"csrf_token": stoken1, "title": "Laptop Fund", "target_amount": "1000.50", "initial_saved": "250.25"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    goal = conn.execute("SELECT id, target_paise, saved_paise FROM budget_goals WHERE user_id = ?", (u1_id,)).fetchone()
    gid = int(goal["id"])
    assert int(goal["target_paise"]) == 100050
    assert int(goal["saved_paise"]) == 25025
    conn.close()

    # Student B IDOR attack on Student A's savings goal -> 403!
    assert sc2.post(f"/budget/goals/{gid}/adjust", data={"csrf_token": stoken2, "direction": "withdraw", "amount": "10"}).status_code == 403
    assert sc2.post(f"/budget/goals/{gid}/delete", data={"csrf_token": stoken2}).status_code == 403

    # Overdraft blocked
    over = sc1.post(f"/budget/goals/{gid}/adjust", data={"csrf_token": stoken1, "direction": "withdraw", "amount": "500"}, follow_redirects=True)
    assert b"Cannot withdraw more than the saved balance" in over.data

    # Top up reaches Completed cleanly (250.25 + 750.25 = 1000.50 = 100050 paise!)
    sc1.post(f"/budget/goals/{gid}/adjust", data={"csrf_token": stoken1, "direction": "add", "amount": "750.25"}, follow_redirects=True)
    conn = database.get_connection(app.config["DATABASE_PATH"])
    g_after = conn.execute("SELECT saved_paise, status FROM budget_goals WHERE id = ?", (gid,)).fetchone()
    conn.close()
    assert int(g_after["saved_paise"]) == 100050
    assert g_after["status"] == "Completed"
