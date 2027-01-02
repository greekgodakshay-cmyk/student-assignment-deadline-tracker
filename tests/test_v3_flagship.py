"""V3.0 Flagship Enterprise test suite:
- Institutional Gradebook Matrix, Indian 10-pt CGPA & formula-safe CSV export
- Student Official Transcript & deterministic achievement milestones
- Offline Submission Integrity & Similarity Engine (SHA-256 exact match +
  5-word shingle Jaccard overlap for TXT/DOCX + safe XML entity guard)
- Official Coursework Kanban Board
- Personal Budget Recurring Monthly Bills (idempotent logging, integer paise, RBAC/IDOR 403)
  & 6-month cashflow trend
- Institutional Settings & site-wide notice banner (RBAC + audit logged)
- Command Palette API (/api/v1/command-search) strict role isolation & LIKE escaping
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta

import database
from security import hash_password
from tests.conftest import login_user, register_user
from v3_services import _extract_document_text, pct_to_grade


def _docx_with_text(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def _create_admin(app, email: str = "dean@example.com", password: str = "DeanPass@123"):
    conn = database.get_connection(app.config["DATABASE_PATH"])
    try:
        conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, is_active, session_version)
            VALUES ('Dean Mentor', ?, ?, 'ADMIN', 1, 1)
            """,
            (email, hash_password(password)),
        )
        conn.commit()
    finally:
        conn.close()
    return email, password


def test_grade_scale_and_xml_entity_guard(tmp_path):
    assert pct_to_grade(95) == ("O", 10.0)
    assert pct_to_grade(84) == ("A+", 9.0)
    assert pct_to_grade(72) == ("A", 8.0)
    assert pct_to_grade(63) == ("B+", 7.0)
    assert pct_to_grade(52) == ("B", 6.0)
    assert pct_to_grade(47) == ("C", 5.0)
    assert pct_to_grade(41) == ("P", 4.0)
    assert pct_to_grade(35) == ("F", 0.0)
    assert pct_to_grade(None) == ("—", 0.0)

    # XML entity expansion bomb must return empty string safely
    bomb_docx = tmp_path / "bomb.docx"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", '<!DOCTYPE lolz [<!ENTITY lol "lol">]><root>&lol;</root>')
    bomb_docx.write_bytes(buf.getvalue())
    assert _extract_document_text(bomb_docx, "DOCX") == ""


def test_v3_flagship_end_to_end_gradebook_similarity_transcript_settings_bills_cmdk(app):
    email, pw = _create_admin(app)
    ac = app.test_client()
    atoken = login_user(ac, email, pw)

    sc1 = app.test_client()
    register_user(sc1, "Kavya Shetty", "kavya@example.com", "Password@123")
    stoken1 = login_user(sc1, "kavya@example.com", "Password@123")

    sc2 = app.test_client()
    register_user(sc2, "Arjun Menon", "arjun@example.com", "Password@123")
    stoken2 = login_user(sc2, "arjun@example.com", "Password@123")

    sc3 = app.test_client()
    register_user(sc3, "Neha Iyer", "neha@example.com", "Password@123")
    stoken3 = login_user(sc3, "neha@example.com", "Password@123")

    # 1. Institutional Settings & Site-Wide Notice Banner (Student blocked 403)
    assert sc1.get("/admin/settings").status_code == 403
    assert sc1.post("/admin/settings", data={"csrf_token": stoken1, "institution_name": "Hack"}).status_code == 403

    ac.post(
        "/admin/settings",
        data={
            "csrf_token": atoken,
            "institution_name": "Sovereign Tech University",
            "department_name": "AI & Systems",
            "academic_year": "2026-27",
            "pass_percentage": "40",
            "late_grace_minutes": "15",
            "notice_banner": "Finals rubric published!",
        },
        follow_redirects=True,
    )
    dash_html = sc1.get("/dashboard").get_data(as_text=True)
    assert "Sovereign Tech University" in dash_html
    assert "Finals rubric published!" in dash_html

    # 2. Command Palette strict role isolation
    anon = app.test_client()
    assert anon.get("/api/v1/command-search").status_code == 401
    stu_cmd = sc1.get("/api/v1/command-search?q=arjun").get_json()["items"]
    assert all("arjun" not in i["title"].lower() for i in stu_cmd), "Students must NOT search other students!"
    adm_cmd = ac.get("/api/v1/command-search?q=arjun").get_json()["items"]
    assert any("Arjun Menon" in i["title"] for i in adm_cmd)
    # LIKE wildcard escaping check
    assert sc1.get("/api/v1/command-search?q=100%25_test").status_code == 200

    # 3. Create subject + published assignment; upload exact dup + near dup + unique doc
    ac.post(
        "/admin/subjects/create",
        data={"csrf_token": atoken, "name": "Machine Learning", "code": "ML501", "enroll_now": "1", "target_mode": "all"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    sid = int(conn.execute("SELECT id FROM academic_subjects WHERE code = 'ML501'").fetchone()["id"])
    conn.close()

    due = (date.today() + timedelta(days=4)).isoformat()
    ac.post(
        "/admin/assignments/create",
        data={
            "csrf_token": atoken,
            "title": "Gradient Descent Paper",
            "subject_id": str(sid),
            "description": "Write analysis",
            "deadline_date": due,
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
    aid = int(conn.execute("SELECT id FROM official_assignments WHERE title = 'Gradient Descent Paper'").fetchone()["id"])
    conn.close()

    shared_text = "stochastic gradient descent optimizes convex neural loss functions efficiently across mini batches"
    identical_docx = _docx_with_text(shared_text)
    sc1.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken1, "document": (io.BytesIO(identical_docx), "kavya.docx")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    # Exact identical DOCX bytes -> SHA-256 100% Exact Match!
    sc2.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken2, "document": (io.BytesIO(identical_docx), "arjun.docx")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    # Paraphrased/high overlap TXT
    sc3.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken3, "document": (io.BytesIO((shared_text + " with adaptive learning rates").encode()), "neha.txt")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    # 4. Similarity Engine RBAC & detection
    assert sc1.get(f"/admin/assignments/{aid}/similarity").status_code == 403
    sim_html = ac.get(f"/admin/assignments/{aid}/similarity").get_data(as_text=True)
    assert "Exact Match" in sim_html
    assert "100.0%" in sim_html
    assert "High" in sim_html

    # 5. Evaluate students -> Gradebook Matrix & Transcript CGPA/Achievements
    conn = database.get_connection(app.config["DATABASE_PATH"])
    sub1 = int(conn.execute("SELECT id FROM submissions WHERE original_filename = 'kavya.docx'").fetchone()["id"])
    sub2 = int(conn.execute("SELECT id FROM submissions WHERE original_filename = 'arjun.docx'").fetchone()["id"])
    conn.close()
    ac.post(f"/admin/submissions/{sub1}/evaluate", data={"csrf_token": atoken, "evaluation_status": "Evaluated", "marks": "94", "feedback": "Outstanding"}, follow_redirects=True)
    ac.post(f"/admin/submissions/{sub2}/evaluate", data={"csrf_token": atoken, "evaluation_status": "Evaluated", "marks": "72", "feedback": "Good"}, follow_redirects=True)

    assert sc1.get("/admin/gradebook").status_code == 403
    assert sc1.get("/admin/gradebook/export-csv").status_code == 403

    gb_html = ac.get(f"/admin/gradebook?subject_id={sid}").get_data(as_text=True)
    assert "Kavya Shetty" in gb_html
    assert "94" in gb_html
    assert "83.0" in gb_html  # class average of 94 and 72

    gb_csv = ac.get(f"/admin/gradebook/export-csv?subject_id={sid}").get_data(as_text=True)
    assert "Grade Point" in gb_csv
    assert "10.0" in gb_csv

    # Student Kanban board & Official Transcript
    board_html = sc1.get("/my-assignments/board").get_data(as_text=True)
    assert "Official Coursework Board" in board_html
    assert "Gradient Descent Paper" in board_html

    assert ac.get("/my-transcript").status_code == 403
    tr_html = sc1.get("/my-transcript").get_data(as_text=True)
    assert "Sovereign Tech University" in tr_html
    assert "10.0" in tr_html  # CGPA for 94%
    assert "High Distinction" in tr_html
    assert "Subject Master" in tr_html
    assert "Zero-Overdue Guard" in tr_html

    # 6. Personal Budget Recurring Bills (idempotent logging, integer paise, Mentor/IDOR 403)
    assert ac.post("/budget/bills/add", data={"csrf_token": atoken, "title": "Hack", "amount": "500", "due_day": "5"}).status_code == 403
    sc1.post(
        "/budget/bills/add",
        data={"csrf_token": stoken1, "title": "Hostel Rent", "category": "Hostel / Rent", "amount": "8500.50", "due_day": "5"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    bill = conn.execute("SELECT id, amount_paise FROM budget_recurring_bills WHERE title = 'Hostel Rent'").fetchone()
    bid = int(bill["id"])
    assert int(bill["amount_paise"]) == 850050
    conn.close()

    ym = date.today().strftime("%Y-%m")
    # IDOR blocked for student 2
    assert sc2.post(f"/budget/bills/{bid}/log", data={"csrf_token": stoken2, "year_month": ym}).status_code == 403
    assert sc2.post(f"/budget/bills/{bid}/delete", data={"csrf_token": stoken2}).status_code == 403

    # Log once -> creates 1 expense; log second time in same month -> idempotent skip!
    sc1.post(f"/budget/bills/{bid}/log", data={"csrf_token": stoken1, "year_month": ym}, follow_redirects=True)
    dup_log = sc1.post(f"/budget/bills/{bid}/log", data={"csrf_token": stoken1, "year_month": ym}, follow_redirects=True)
    assert b"already logged" in dup_log.data

    conn = database.get_connection(app.config["DATABASE_PATH"])
    tx_cnt = int(conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE amount_paise = 850050").fetchone()[0])
    conn.close()
    assert tx_cnt == 1

    budget_html = sc1.get(f"/budget/?month={ym}").get_data(as_text=True)
    assert "6-Month Cashflow Trend" in budget_html
    assert "Logged " + ym in budget_html
