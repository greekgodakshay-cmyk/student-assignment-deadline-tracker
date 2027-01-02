"""Enterprise V2.1 test suite: Observability, Hot Backups, Security Hardening,
Batch Aggregation Parity, Audit Pro, Bulk Student CSV Import/Export,
Bulk Submission Evaluation, Grading Analytics, iCalendar (.ics), and Receipts.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import database
from security import (
    escape_like,
    hash_password,
    ics_escape,
    sanitize_download_filename,
    validate_document_upload,
    validate_internal_redirect,
)
from tests.conftest import extract_csrf, login_user, register_user
from v2_services import (
    compute_assignment_score_stats,
    get_all_student_official_summaries,
    get_student_official_summary,
)


def _pdf(label: str = "Enterprise") -> bytes:
    return (
        b"%PDF-1.4\n1 0 obj<<>>endobj\n"
        + f"% {label}\n".encode("ascii")
        + b"trailer<<>>\n%%EOF\n"
    )


def _create_admin(app, email: str = "chief@example.com", password: str = "ChiefPass@123"):
    conn = database.get_connection(app.config["DATABASE_PATH"])
    try:
        conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, is_active, session_version)
            VALUES ('Chief Mentor', ?, ?, 'ADMIN', 1, 1)
            """,
            (email, hash_password(password)),
        )
        conn.commit()
    finally:
        conn.close()
    return email, password


def test_healthz_readyz_and_request_headers(client):
    h = client.get("/healthz")
    assert h.status_code == 200
    hdata = h.get_json()
    assert hdata["status"] == "ok"
    assert hdata["version"] == "3.0.0"
    assert "X-Request-ID" in h.headers
    assert "X-Response-Time-Ms" in h.headers

    # Valid client request ID echoed safely
    echo = client.get("/healthz", headers={"X-Request-ID": "trace-abc-123"})
    assert echo.headers["X-Request-ID"] == "trace-abc-123"

    # Malformed request ID replaced
    bad = client.get("/healthz", headers={"X-Request-ID": "bad header value!!;"})
    assert bad.headers["X-Request-ID"] != "bad header value!!;"

    r = client.get("/readyz")
    assert r.status_code == 200
    rdata = r.get_json()
    assert rdata["status"] == "ready"
    assert rdata["checks"]["database"]["ok"] is True


def test_session_version_missing_forces_logout(app):
    c = app.test_client()
    register_user(c, "Ver Student", "ver@example.com", "Password@123")
    login_user(c, "ver@example.com", "Password@123")
    assert c.get("/dashboard").status_code == 200

    # Tamper session to drop session_version -> must clear session and redirect to login
    with c.session_transaction() as sess:
        sess.pop("session_version", None)
    resp = c.get("/dashboard", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_security_helper_guards():
    assert escape_like("100%_done\\x") == "100\\%\\_done\\\\x"
    assert "\r" not in sanitize_download_filename('evil\r\n"file.pdf')
    assert "/" not in sanitize_download_filename("../../secret.pdf")
    assert sanitize_download_filename("..\\..\\evil.pdf") == "evil.pdf"

    assert validate_internal_redirect("/admin/assignments/1", "/admin/") == "/admin/assignments/1"
    assert validate_internal_redirect("//evil.com/admin/", "/admin/") is None
    assert validate_internal_redirect("/admin/\\evil.com", "/admin/") is None
    assert validate_internal_redirect("https://evil.com", "/admin/") is None
    assert validate_internal_redirect("/dashboard", "/admin/") is None

    assert ics_escape("Lab, Part 1; Intro\nDue soon\\now") == "Lab\\, Part 1\\; Intro\\nDue soon\\\\now"

    # High-ratio zip bomb (>200x & >1MB uncompressed) must be rejected
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("word/document.xml", "A" * (2 * 1024 * 1024))
    ok, _, err = validate_document_upload("bomb.docx", buf.getvalue(), frozenset({"docx"}), 20 * 1024 * 1024)
    assert not ok
    assert "compression ratio" in err.lower() or "zip bomb" in err.lower()


def test_ops_console_backups_and_rbac(app):
    email, pw = _create_admin(app)

    # Student must receive 403 on /admin/system and backup download
    sc = app.test_client()
    register_user(sc, "S1", "s1@example.com", "Password@123")
    stoken = login_user(sc, "s1@example.com", "Password@123")
    assert sc.get("/admin/system").status_code == 403
    assert sc.post("/admin/system/backup", data={"csrf_token": stoken}).status_code == 403

    # Admin accesses console, creates verified backup, downloads it
    ac = app.test_client()
    atoken = login_user(ac, email, pw)
    sys_page = ac.get("/admin/system")
    assert sys_page.status_code == 200
    assert b"WAL" in sys_page.data
    assert b"Argon2id" in sys_page.data

    res = ac.post("/admin/system/backup", data={"csrf_token": atoken, "label": "e2e_snap"}, follow_redirects=True)
    assert res.status_code == 200
    assert b"Verified backup created" in res.data

    backups = database.list_backups(app.config["BACKUP_FOLDER"])
    assert len(backups) == 1
    fname = backups[0]["filename"]

    with ac.get(f"/admin/system/backups/{fname}/download") as dl:
        assert dl.status_code == 200
        assert dl.data.startswith(b"SQLite format 3")

    # Malicious backup filename rejected
    assert ac.get("/admin/system/backups/..%2Fassignments.db/download").status_code in (400, 404)
    assert ac.get("/admin/system/backups/evil.db/download").status_code == 400

    # Retention pruning check
    for i in range(4):
        database.create_hot_backup(
            app.config["DATABASE_PATH"],
            app.config["BACKUP_FOLDER"],
            max_retained=2,
            label=f"prune_{i}",
        )
    assert len(database.list_backups(app.config["BACKUP_FOLDER"])) == 2


def test_enterprise_workflows_csv_batch_stats_ics_and_receipt(app):
    email, pw = _create_admin(app)
    ac = app.test_client()
    atoken = login_user(ac, email, pw)

    # 1. Bulk Student CSV Import (1 valid, 1 blocked .in domain, 1 missing name)
    csv_payload = (
        "name,email,usn,department,semester,section\n"
        "=DangerName,csv1@example.com,1CS26CS001,CSE,5,A\n"
        "Blocked User,bad@college.ac.in,1CS26CS002,CSE,5,A\n"
        ",noname@example.com,1CS26CS003,CSE,5,A\n"
        "Second Student,csv2@example.com,1CS26CS004,CSE,5,A\n"
    ).encode("utf-8")
    imp = ac.post(
        "/admin/students/import-csv",
        data={"csrf_token": atoken, "csv_file": (io.BytesIO(csv_payload), "students.csv")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert imp.status_code == 200
    html = imp.get_data(as_text=True)
    assert "Temporary Credentials (Shown Once)" in html
    assert "csv1@example.com" in html
    assert "csv2@example.com" in html
    assert "Skipped Import Rows" in html

    # Refreshing /admin/students must NOT show temp passwords again
    again = ac.get("/admin/students").get_data(as_text=True)
    assert "Temporary Credentials (Shown Once)" not in again

    # Export students CSV must neutralize '=DangerName' formula injection & log audit
    exp_st = ac.get("/admin/students/export-csv")
    assert exp_st.status_code == 200
    assert "'=DangerName" in exp_st.get_data(as_text=True)

    # 2. Register clean student, create subject, enroll all, publish assignment with material
    sc1 = app.test_client()
    register_user(sc1, "Maya Rao", "maya@example.com", "Password@123")
    stoken1 = login_user(sc1, "maya@example.com", "Password@123")

    sc2 = app.test_client()
    register_user(sc2, "Rohan Das", "rohan@example.com", "Password@123")
    stoken2 = login_user(sc2, "rohan@example.com", "Password@123")

    ac.post(
        "/admin/subjects/create",
        data={"csrf_token": atoken, "name": "Distributed Systems", "code": "CS701", "enroll_now": "1", "target_mode": "all"},
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    sid = int(conn.execute("SELECT id FROM academic_subjects WHERE code = 'CS701'").fetchone()["id"])
    conn.close()

    due = (date.today() + timedelta(days=5)).isoformat()
    ac.post(
        "/admin/assignments/create",
        data={
            "csrf_token": atoken,
            "title": "Raft Consensus Lab",
            "subject_id": str(sid),
            "description": "Implement leader election",
            "deadline_date": due,
            "deadline_time": "23:59",
            "max_marks": "100",
            "allow_late": "1",
            "allow_resubmission": "1",
            "action": "publish",
            "target_mode": "enrolled",
            "attachment": (io.BytesIO(_pdf("Material v1")), "guide_v1.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    conn = database.get_connection(app.config["DATABASE_PATH"])
    asg = conn.execute("SELECT id, attachment_stored_name FROM official_assignments WHERE title = 'Raft Consensus Lab'").fetchone()
    aid = int(asg["id"])
    old_mat = Path(app.config["MATERIALS_FOLDER"]) / asg["attachment_stored_name"]
    assert old_mat.is_file()
    conn.close()

    # Replace material on edit -> old file must be cleaned up!
    ac.post(
        f"/admin/assignments/{aid}/edit",
        data={
            "csrf_token": atoken,
            "title": "Raft Consensus Lab",
            "subject_id": str(sid),
            "description": "Updated",
            "deadline_date": due,
            "deadline_time": "23:59",
            "max_marks": "100",
            "allow_late": "1",
            "allow_resubmission": "1",
            "action": "keep",
            "attachment": (io.BytesIO(_pdf("Material v2")), "guide_v2.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert not old_mat.is_file(), "Old replaced reference material should be removed after commit"

    # 3. Both students submit; test .ics export and submission receipt isolation
    ics_all = sc1.get("/my-assignments/calendar.ics")
    assert ics_all.status_code == 200
    ics_text = ics_all.get_data(as_text=True)
    assert "BEGIN:VCALENDAR" in ics_text
    assert "Raft Consensus Lab" in ics_text

    ics_one = sc1.get(f"/my-assignments/{aid}/calendar.ics")
    assert ics_one.status_code == 200
    assert "BEGIN:VEVENT" in ics_one.get_data(as_text=True)

    sc1.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken1, "document": (io.BytesIO(_pdf("Maya v1")), "maya_raft.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    sc2.post(
        f"/my-assignments/{aid}/submit",
        data={"csrf_token": stoken2, "document": (io.BytesIO(_pdf("Rohan v1")), "rohan_raft.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    conn = database.get_connection(app.config["DATABASE_PATH"])
    subs = conn.execute("SELECT id, student_id, sha256_hash FROM submissions ORDER BY id ASC").fetchall()
    sub1_id, sub2_id = int(subs[0]["id"]), int(subs[1]["id"])
    sha1 = subs[0]["sha256_hash"]
    # Batch summary parity check against individual summary
    batch = get_all_student_official_summaries(conn)
    for row in conn.execute("SELECT id FROM users WHERE role = 'STUDENT'").fetchall():
        uid = int(row["id"])
        single = get_student_official_summary(conn, uid)
        for key in single:
            assert batch[uid][key] == single[key], f"Mismatch for user {uid} key {key}"
    conn.close()

    # Receipt owner isolation: sc1 can view sub1 receipt, NOT sub2; admin cannot view student receipt route
    rec1 = sc1.get(f"/submissions/{sub1_id}/receipt")
    assert rec1.status_code == 200
    assert sha1 in rec1.get_data(as_text=True)
    assert sc1.get(f"/submissions/{sub2_id}/receipt").status_code == 403
    assert ac.get(f"/submissions/{sub1_id}/receipt").status_code == 403

    # 4. Bulk evaluate both submissions to Under Review, then evaluate marks
    bulk = ac.post(
        "/admin/submissions/bulk-evaluate",
        data={
            "csrf_token": atoken,
            "bulk_status": "Under Review",
            "bulk_feedback": "Initial check complete",
            "submission_ids": [str(sub1_id), str(sub2_id)],
        },
        follow_redirects=True,
    )
    assert bulk.status_code == 200
    assert b"Updated 2 submission(s) to Under Review" in bulk.data

    ac.post(
        f"/admin/submissions/{sub1_id}/evaluate",
        data={"csrf_token": atoken, "evaluation_status": "Evaluated", "marks": "92", "feedback": "Excellent"},
        follow_redirects=True,
    )
    ac.post(
        f"/admin/submissions/{sub2_id}/evaluate",
        data={"csrf_token": atoken, "evaluation_status": "Evaluated", "marks": "78", "feedback": "Solid"},
        follow_redirects=True,
    )

    detail = ac.get(f"/admin/assignments/{aid}").get_data(as_text=True)
    assert "Grading &amp; Timeliness Analytics" in detail
    assert "85.0" in detail  # mean of 92 and 78

    # Submissions CSV export & Audit CSV export + filters
    sub_csv = ac.get("/admin/submissions/export-csv")
    assert sub_csv.status_code == 200
    assert sha1 in sub_csv.get_data(as_text=True)

    aud_page = ac.get("/admin/audit?role=ADMIN&action=submissions_bulk_evaluated")
    assert aud_page.status_code == 200
    assert b"submissions_bulk_evaluated" in aud_page.data

    aud_csv = ac.get("/admin/audit/export-csv")
    assert aud_csv.status_code == 200
    assert b"Timestamp,Actor,Role,Action" in aud_csv.data

    # Nonexistent announcement archive returns 404 (not silent success)
    assert ac.post("/admin/announcements/99999/archive", data={"csrf_token": atoken}).status_code == 404

    # Score stats unit sanity
    st = compute_assignment_score_stats(
        [
            {"is_overdue": False, "submission": {"evaluation_status": "Evaluated", "is_late": 0, "marks": 92}},
            {"is_overdue": False, "submission": {"evaluation_status": "Evaluated", "is_late": 1, "marks": 78}},
            {"is_overdue": True, "submission": None},
        ],
        100.0,
    )
    assert st["mean_score"] == 85.0
    assert st["median_score"] == 85.0
    assert st["min_score"] == 78.0
    assert st["max_score"] == 92.0
    assert st["on_time"] == 1 and st["late"] == 1 and st["overdue"] == 1


def test_legacy_convert_rejects_missing_subject(app):
    email, pw = _create_admin(app)
    ac = app.test_client()
    atoken = login_user(ac, email, pw)
    conn = database.get_connection(app.config["DATABASE_PATH"])
    try:
        admin_id = int(conn.execute("SELECT id FROM users WHERE role = 'ADMIN'").fetchone()["id"])
        ps = conn.execute("INSERT INTO subjects (user_id, subject_name, subject_code) VALUES (?, 'Old Subj', 'OLD1')", (admin_id,))
        pa = conn.execute(
            "INSERT INTO assignments (user_id, subject_id, title, due_date, priority, status) VALUES (?, ?, 'Old Task', '2026-12-30', 'Medium', 'Pending')",
            (admin_id, ps.lastrowid),
        )
        aid = int(pa.lastrowid)
        conn.commit()
    finally:
        conn.close()

    res = ac.post(
        f"/admin/legacy/convert-assignment/{aid}",
        data={"csrf_token": atoken, "target_subject_id": "999999"},
        follow_redirects=True,
    )
    assert res.status_code == 200
    assert b"does not exist" in res.data
