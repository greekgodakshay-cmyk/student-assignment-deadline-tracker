"""ADMIN / MENTOR / TEACHER blueprint.

Every endpoint independently enforces @admin_required.
Never exposes student passwords, password hashes, or personal financial data.
"""

from __future__ import annotations

import csv
import io
import mimetypes
import re
import secrets
import sqlite3
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Optional

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

import database
from authz import admin_required
from security import (
    ARGON2_AVAILABLE,
    EMAIL_VALIDATOR_AVAILABLE,
    check_password_strength,
    compute_sha256,
    csv_safe_cell,
    escape_like,
    hash_password,
    sanitize_download_filename,
    validate_document_upload,
    validate_internal_redirect,
    validate_registration_email,
    verify_password,
)
from services import format_file_size, safe_original_filename
from time_utils import format_ist_display, is_past_deadline, now_ist, now_ist_iso, today_ist
from v2_services import (
    SUBJECT_COLORS,
    SUBJECT_ICONS,
    _empty_student_summary,
    build_mentor_dashboard_data,
    compute_assignment_score_stats,
    compute_student_risk_profile,
    create_notification,
    distribute_official_assignment,
    enroll_students,
    get_all_student_official_summaries,
    get_latest_submission_map,
    get_student_official_summary,
    log_audit,
)
from v3_services import (
    build_gradebook_matrix,
    build_similarity_report,
    get_system_settings,
    update_system_settings,
)

_BACKUP_NAME_RE = re.compile(r"^assignments_[A-Za-z0-9_-]{1,24}_\d{8}_\d{6}_\d{6}\.db$")

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


def _safe_folder_path(folder_key: str, stored_name: str) -> Path:
    base = Path(current_app.config[folder_key]).resolve()
    base.mkdir(parents=True, exist_ok=True)
    safe = Path(stored_name).name
    target = (base / safe).resolve()
    if not target.is_relative_to(base) or target == base:
        abort(400)
    return target


def _resolve_target_students(db: sqlite3.Connection, form: Any) -> list[int]:
    mode = (form.get("target_mode") or "all").strip()
    if mode == "all":
        rows = db.execute("SELECT id FROM users WHERE role = 'STUDENT' AND is_active = 1").fetchall()
        return [int(r["id"]) for r in rows]
    if mode == "department":
        dept = (form.get("target_department") or "").strip()
        if not dept:
            return []
        rows = db.execute(
            "SELECT id FROM users WHERE role = 'STUDENT' AND is_active = 1 AND LOWER(COALESCE(department,'')) = LOWER(?)",
            (dept,),
        ).fetchall()
        return [int(r["id"]) for r in rows]
    if mode == "semester":
        try:
            sem = int(form.get("target_semester") or "0")
        except ValueError:
            return []
        rows = db.execute(
            "SELECT id FROM users WHERE role = 'STUDENT' AND is_active = 1 AND semester = ?",
            (sem,),
        ).fetchall()
        return [int(r["id"]) for r in rows]
    if mode == "section":
        sec = (form.get("target_section") or "").strip()
        sem_raw = (form.get("target_semester") or "").strip()
        if not sec:
            return []
        if sem_raw:
            try:
                sem = int(sem_raw)
            except ValueError:
                return []
            rows = db.execute(
                "SELECT id FROM users WHERE role = 'STUDENT' AND is_active = 1 AND LOWER(COALESCE(section,'')) = LOWER(?) AND semester = ?",
                (sec, sem),
            ).fetchall()
        else:
            rows = db.execute(
                "SELECT id FROM users WHERE role = 'STUDENT' AND is_active = 1 AND LOWER(COALESCE(section,'')) = LOWER(?)",
                (sec,),
            ).fetchall()
        return [int(r["id"]) for r in rows]
    if mode == "selected":
        out = []
        for raw in form.getlist("student_ids"):
            try:
                out.append(int(raw))
            except ValueError:
                pass
        return out
    return []


# ---------------------------------------------------------------------------
# 1. Mentor Dashboard
# ---------------------------------------------------------------------------

@admin_bp.route("")
@admin_bp.route("/")
@admin_required
def dashboard() -> Any:
    db = database.get_db()
    data = build_mentor_dashboard_data(db)
    return render_template("admin/dashboard.html", data=data)


# ---------------------------------------------------------------------------
# 2. Student Management
# ---------------------------------------------------------------------------

@admin_bp.route("/students")
@admin_required
def students() -> Any:
    db = database.get_db()
    q = (request.args.get("q") or "").strip()
    dept = (request.args.get("department") or "").strip()
    sem_raw = (request.args.get("semester") or "").strip()
    section = (request.args.get("section") or "").strip()
    subject_raw = (request.args.get("subject_id") or "").strip()
    completion = (request.args.get("completion") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    sort = (request.args.get("sort") or "name").strip()
    try:
        page = max(1, int(request.args.get("page") or "1"))
    except ValueError:
        page = 1
    per_page = 15

    clauses = ["u.role = 'STUDENT'"]
    params: list[Any] = []
    if q:
        like = f"%{escape_like(q)}%"
        clauses.append("(u.name LIKE ? ESCAPE '\\' OR COALESCE(u.usn,'') LIKE ? ESCAPE '\\' OR u.email LIKE ? ESCAPE '\\')")
        params.extend([like, like, like])
    if dept:
        clauses.append("LOWER(COALESCE(u.department,'')) = LOWER(?)")
        params.append(dept)
    if sem_raw:
        try:
            clauses.append("u.semester = ?")
            params.append(int(sem_raw))
        except ValueError:
            pass
    if section:
        clauses.append("LOWER(COALESCE(u.section,'')) = LOWER(?)")
        params.append(section)
    if status_filter == "active":
        clauses.append("u.is_active = 1")
    elif status_filter == "disabled":
        clauses.append("u.is_active = 0")
    if subject_raw:
        try:
            sid = int(subject_raw)
            clauses.append(
                "EXISTS (SELECT 1 FROM subject_enrollments se WHERE se.student_id = u.id AND se.subject_id = ? AND se.status = 'Active')"
            )
            params.append(sid)
        except ValueError:
            pass

    rows = db.execute(
        f"""
        SELECT u.id, u.name, u.usn, u.email, u.department, u.semester, u.section,
               u.is_active, u.last_login_at, u.created_at
        FROM users u
        WHERE {' AND '.join(clauses)}
        ORDER BY LOWER(u.name) ASC
        """,
        params,
    ).fetchall()

    # Batch-compute ALL student summaries in O(1) SQL queries (eliminates N+1!)
    summary_map = get_all_student_official_summaries(db)
    enriched = []
    for r in rows:
        sid = int(r["id"])
        summary = summary_map.get(sid, _empty_student_summary())
        if completion == "low" and summary["completion_pct"] >= 50:
            continue
        if completion == "mid" and not (50 <= summary["completion_pct"] < 80):
            continue
        if completion == "high" and summary["completion_pct"] < 80:
            continue
        if completion == "attention" and summary["overdue"] == 0 and summary["completion_pct"] >= 50:
            continue
        enriched.append({**dict(r), **summary})

    if sort == "completion_desc":
        enriched.sort(key=lambda x: (-x["completion_pct"], x["name"].lower()))
    elif sort == "completion_asc":
        enriched.sort(key=lambda x: (x["completion_pct"], x["name"].lower()))
    elif sort == "overdue":
        enriched.sort(key=lambda x: (-x["overdue"], x["completion_pct"], x["name"].lower()))
    elif sort == "recent":
        enriched.sort(key=lambda x: (x["last_login_at"] or ""), reverse=True)
    else:
        enriched.sort(key=lambda x: x["name"].lower())

    total_count = len(enriched)
    total_pages = max(1, (total_count + per_page - 1) // per_page)
    page = min(page, total_pages)
    page_items = enriched[(page - 1) * per_page : page * per_page]

    departments = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT department FROM users WHERE role = 'STUDENT' AND department IS NOT NULL AND TRIM(department) != '' ORDER BY department"
        ).fetchall()
    ]
    sections = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT section FROM users WHERE role = 'STUDENT' AND section IS NOT NULL AND TRIM(section) != '' ORDER BY section"
        ).fetchall()
    ]
    all_subjects = db.execute(
        "SELECT id, name, code FROM academic_subjects WHERE status = 'Active' ORDER BY LOWER(name)"
    ).fetchall()

    import_creds = session.pop("_last_import_creds", None)
    import_skipped = session.pop("_last_import_skipped", None)
    return render_template(
        "admin/students.html",
        students=page_items,
        total_count=total_count,
        page=page,
        total_pages=total_pages,
        filters={
            "q": q,
            "department": dept,
            "semester": sem_raw,
            "section": section,
            "subject_id": subject_raw,
            "completion": completion,
            "status": status_filter,
            "sort": sort,
        },
        departments=departments,
        sections=sections,
        subjects=all_subjects,
        import_creds=import_creds,
        import_skipped=import_skipped,
    )


@admin_bp.route("/students/export-csv")
@admin_required
def export_students_csv() -> Any:
    """Export the student directory and official academic progress (zero financial data)."""
    db = database.get_db()
    rows = db.execute(
        """
        SELECT id, name, usn, email, department, semester, section, is_active, last_login_at, created_at
        FROM users WHERE role = 'STUDENT' ORDER BY LOWER(name) ASC
        """
    ).fetchall()
    summary_map = get_all_student_official_summaries(db)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Name", "USN", "Email", "Department", "Semester", "Section",
        "Account Status", "Enrolled Subjects", "Assigned", "Submitted",
        "Overdue", "Completion %", "Avg Marks %", "Last Login (IST)",
    ])
    for r in rows:
        sm = summary_map.get(int(r["id"]), _empty_student_summary())
        writer.writerow([
            csv_safe_cell(r["name"]),
            csv_safe_cell(r["usn"] or ""),
            csv_safe_cell(r["email"]),
            csv_safe_cell(r["department"] or ""),
            csv_safe_cell(r["semester"] or ""),
            csv_safe_cell(r["section"] or ""),
            csv_safe_cell("Active" if r["is_active"] else "Disabled"),
            csv_safe_cell(sm["enrolled_subjects"]),
            csv_safe_cell(sm["total_assigned"]),
            csv_safe_cell(sm["submitted"]),
            csv_safe_cell(sm["overdue"]),
            csv_safe_cell(sm["completion_pct"]),
            csv_safe_cell(sm["avg_marks_pct"] if sm["avg_marks_pct"] is not None else ""),
            csv_safe_cell(r["last_login_at"] or ""),
        ])
    log_audit(
        db, g.user["id"], "ADMIN", "students_csv_exported", "user",
        f"Exported student directory CSV ({len(rows)} student row(s)).", None, request.remote_addr,
    )
    db.commit()
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="student_directory.csv"'},
    )


@admin_bp.route("/students/import-csv", methods=["POST"])
@admin_required
def import_students_csv() -> Any:
    """Bulk-provision student accounts from CSV with offline email policy, dedupe, and Argon2id temp passwords."""
    file_obj = request.files.get("csv_file")
    if file_obj is None or not file_obj.filename:
        flash("Please choose a CSV file to import.", "error")
        return redirect(url_for("admin.students"))
    raw_name = file_obj.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not raw_name.endswith(".csv"):
        flash("Only .csv files are supported for bulk student import.", "error")
        return redirect(url_for("admin.students"))
    raw_bytes = file_obj.read()
    if len(raw_bytes) == 0 or len(raw_bytes) > 2 * 1024 * 1024:
        flash("CSV file must be non-empty and under 2 MB.", "error")
        return redirect(url_for("admin.students"))
    if b"\x00" in raw_bytes[:4096]:
        flash("Invalid CSV file (binary content detected).", "error")
        return redirect(url_for("admin.students"))
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        flash("CSV file must be UTF-8 encoded.", "error")
        return redirect(url_for("admin.students"))

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        flash("CSV header row is missing.", "error")
        return redirect(url_for("admin.students"))
    norm_headers = {h.strip().lower(): h for h in reader.fieldnames if h}
    if "name" not in norm_headers or "email" not in norm_headers:
        flash("CSV must include at least 'name' and 'email' columns.", "error")
        return redirect(url_for("admin.students"))

    db = database.get_db()
    created: list[dict[str, str]] = []
    skipped: list[str] = []
    max_rows = 200
    ts = now_ist_iso()

    for idx, row in enumerate(reader, start=2):
        if idx - 1 > max_rows:
            skipped.append(f"Row {idx}+: Stopped after {max_rows} rows per batch.")
            break
        name = (row.get(norm_headers["name"]) or "").strip()[:100]
        raw_email = (row.get(norm_headers["email"]) or "").strip()
        usn = (row.get(norm_headers.get("usn", ""), "") or "").strip().upper()[:30]
        dept = (row.get(norm_headers.get("department", ""), "") or "").strip()[:80]
        sem_raw = (row.get(norm_headers.get("semester", ""), "") or "").strip()
        section = (row.get(norm_headers.get("section", ""), "") or "").strip().upper()[:20]

        if not name:
            skipped.append(f"Row {idx}: Missing name.")
            continue
        ok, email, err = validate_registration_email(raw_email)
        if not ok:
            skipped.append(f"Row {idx} ({raw_email or 'blank'}): {err}")
            continue
        semester = int(sem_raw) if sem_raw.isdigit() and 1 <= int(sem_raw) <= 12 else None
        temp_pw = f"Sat-{secrets.token_urlsafe(9)}"
        pw_hash = hash_password(temp_pw)
        try:
            db.execute(
                """
                INSERT INTO users
                    (name, email, password_hash, role, is_active, usn, department, semester, section, session_version, created_at, updated_at)
                VALUES (?, ?, ?, 'STUDENT', 1, ?, ?, ?, ?, 1, ?, ?)
                """,
                (name, email, pw_hash, usn or None, dept or None, semester, section or None, ts, ts),
            )
            created.append({"name": name, "email": email, "usn": usn, "temp_password": temp_pw})
        except sqlite3.IntegrityError:
            skipped.append(f"Row {idx} ({email}): Duplicate email or USN.")

    if created:
        log_audit(
            db, g.user["id"], "ADMIN", "students_bulk_imported", "user",
            f"Bulk imported {len(created)} student account(s); skipped {len(skipped)} row(s).",
            None, request.remote_addr,
        )
        db.commit()

    # Store one-time plaintext temp credentials strictly in user's admin session to display once
    if created:
        session["_last_import_creds"] = created
        flash(f"Imported {len(created)} student(s) successfully." + (f" Skipped {len(skipped)} row(s)." if skipped else ""), "success")
    else:
        flash(f"No students were imported. {len(skipped)} row(s) skipped.", "error")
    if skipped:
        session["_last_import_skipped"] = skipped[:20]
    return redirect(url_for("admin.students"))


@admin_bp.route("/students/<int:student_id>")
@admin_required
def student_detail(student_id: int) -> Any:
    db = database.get_db()
    # Explicitly exclude password_hash and any financial tables!
    student = db.execute(
        """
        SELECT id, name, usn, email, department, semester, section,
               is_active, last_login_at, created_at
        FROM users
        WHERE id = ? AND role = 'STUDENT'
        """,
        (student_id,),
    ).fetchone()
    if student is None:
        abort(404)

    summary = get_student_official_summary(db, student_id)
    pending_ext = int(
        db.execute(
            "SELECT COUNT(*) FROM extension_requests WHERE student_id = ? AND status = 'Pending'",
            (student_id,),
        ).fetchone()[0]
    )
    risk_profile = compute_student_risk_profile(summary, pending_extensions=pending_ext)
    enrollments = db.execute(
        """
        SELECT se.*, s.name, s.code, s.color, s.semester, s.department
        FROM subject_enrollments se
        JOIN academic_subjects s ON s.id = se.subject_id
        WHERE se.student_id = ?
        ORDER BY se.status ASC, LOWER(s.name) ASC
        """,
        (student_id,),
    ).fetchall()

    available_subjects = db.execute(
        """
        SELECT id, name, code FROM academic_subjects
        WHERE status = 'Active'
          AND id NOT IN (
              SELECT subject_id FROM subject_enrollments
              WHERE student_id = ? AND status = 'Active'
          )
        ORDER BY LOWER(name) ASC
        """,
        (student_id,),
    ).fetchall()

    assignments = db.execute(
        """
        SELECT ar.progress_status, ar.assigned_at,
               oa.id AS assignment_id, oa.title, oa.deadline_date, oa.deadline_time,
               oa.max_marks, oa.priority, s.name AS subject_name, s.code AS subject_code
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.student_id = ? AND oa.status = 'Published'
        ORDER BY oa.deadline_date DESC, oa.id DESC
        """,
        (student_id,),
    ).fetchall()

    latest_map = get_latest_submission_map(db, student_id=student_id)
    ref_now = now_ist()
    history = []
    subject_perf: dict[str, dict[str, Any]] = {}
    for a in assignments:
        aid = int(a["assignment_id"])
        sub = latest_map.get((aid, student_id))
        past_dl = is_past_deadline(a["deadline_date"], a["deadline_time"], reference=ref_now)
        history.append({**dict(a), "submission": sub, "is_overdue": past_dl and (sub is None or sub["evaluation_status"] == "Returned for Revision")})
        key = a["subject_name"]
        sp = subject_perf.setdefault(key, {"subject_name": key, "code": a["subject_code"], "total": 0, "done": 0, "marks_obt": 0.0, "marks_pos": 0.0})
        sp["total"] += 1
        if sub is not None and sub["evaluation_status"] != "Returned for Revision":
            sp["done"] += 1
            if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                sp["marks_obt"] += float(sub["marks"])
                sp["marks_pos"] += float(a["max_marks"])

    subject_perf_list = [
        {
            **v,
            "completion_pct": round((v["done"] * 100.0) / v["total"], 1) if v["total"] else 0.0,
            "avg_marks_pct": round((v["marks_obt"] * 100.0) / v["marks_pos"], 1) if v["marks_pos"] else None,
        }
        for v in subject_perf.values()
    ]

    messages = db.execute(
        """
        SELECT dm.*, u.name AS sender_name
        FROM direct_messages dm
        JOIN users u ON u.id = dm.sender_id
        WHERE dm.recipient_id = ?
        ORDER BY dm.created_at DESC, dm.id DESC
        LIMIT 20
        """,
        (student_id,),
    ).fetchall()

    recent_audit = db.execute(
        """
        SELECT * FROM audit_logs
        WHERE (actor_id = ? OR (entity_type = 'user' AND entity_id = ?))
          AND entity_type NOT IN ('budget', 'financial_transaction')
        ORDER BY created_at DESC, id DESC
        LIMIT 15
        """,
        (student_id, student_id),
    ).fetchall()

    return render_template(
        "admin/student_detail.html",
        student=student,
        summary=summary,
        risk_profile=risk_profile,
        enrollments=enrollments,
        available_subjects=available_subjects,
        history=history,
        subject_perf=subject_perf_list,
        messages=messages,
        recent_audit=recent_audit,
    )


@admin_bp.route("/students/<int:student_id>/toggle-status", methods=["POST"])
@admin_required
def toggle_student_status(student_id: int) -> Any:
    db = database.get_db()
    student = db.execute(
        "SELECT id, name, role, is_active FROM users WHERE id = ?",
        (student_id,),
    ).fetchone()
    if student is None:
        abort(404)
    # Guard: sole ADMIN can never be disabled or demoted
    if (student["role"] or "").upper() == "ADMIN":
        flash("The sole administrator account cannot be disabled.", "error")
        return redirect(url_for("admin.students"))

    new_status = 0 if int(student["is_active"]) == 1 else 1
    # Increment session_version to IMMEDIATELY invalidate existing browser sessions!
    db.execute(
        """
        UPDATE users
        SET is_active = ?, session_version = session_version + 1, updated_at = ?
        WHERE id = ?
        """,
        (new_status, now_ist_iso(), student_id),
    )
    action_word = "reactivated" if new_status == 1 else "deactivated"
    log_audit(
        db,
        g.user["id"],
        "ADMIN",
        f"student_{action_word}",
        "user",
        f"Mentor {action_word} student account '{student['name']}' (id={student_id}).",
        student_id,
        request.remote_addr,
    )
    db.commit()
    flash(f"Student account {action_word}.", "success")
    return redirect(url_for("admin.student_detail", student_id=student_id))


@admin_bp.route("/students/<int:student_id>/enroll", methods=["POST"])
@admin_required
def enroll_single_student(student_id: int) -> Any:
    db = database.get_db()
    try:
        subject_id = int(request.form.get("subject_id") or "0")
    except ValueError:
        flash("Invalid subject selected.", "error")
        return redirect(url_for("admin.student_detail", student_id=student_id))
    changed = enroll_students(db, subject_id, [student_id], g.user["id"])
    if changed:
        log_audit(
            db,
            g.user["id"],
            "ADMIN",
            "enrollment_added",
            "enrollment",
            f"Enrolled student id={student_id} into academic subject id={subject_id}.",
            subject_id,
            request.remote_addr,
        )
        db.commit()
        flash("Subject assigned to student.", "success")
    else:
        flash("Student is already enrolled in this subject.", "info")
    return redirect(url_for("admin.student_detail", student_id=student_id))


@admin_bp.route("/students/<int:student_id>/enroll/<int:subject_id>/remove", methods=["POST"])
@admin_required
def remove_student_enrollment(student_id: int, subject_id: int) -> Any:
    db = database.get_db()
    db.execute(
        """
        UPDATE subject_enrollments
        SET status = 'Removed', removed_at = ?
        WHERE student_id = ? AND subject_id = ?
        """,
        (now_ist_iso(), student_id, subject_id),
    )
    log_audit(
        db,
        g.user["id"],
        "ADMIN",
        "enrollment_removed",
        "enrollment",
        f"Removed active enrollment (history preserved) for student id={student_id} from subject id={subject_id}.",
        subject_id,
        request.remote_addr,
    )
    db.commit()
    flash("Subject enrollment removed. Submission history has been preserved.", "success")
    return redirect(url_for("admin.student_detail", student_id=student_id))


@admin_bp.route("/students/<int:student_id>/message", methods=["POST"])
@admin_required
def send_student_message(student_id: int) -> Any:
    db = database.get_db()
    student = db.execute("SELECT id, name FROM users WHERE id = ? AND role = 'STUDENT'", (student_id,)).fetchone()
    if student is None:
        abort(404)
    subject = (request.form.get("subject") or "").strip()
    body = (request.form.get("body") or "").strip()
    if not subject or not body:
        flash("Message subject and content are required.", "error")
        return redirect(url_for("admin.student_detail", student_id=student_id))
    cur = db.execute(
        """
        INSERT INTO direct_messages (sender_id, recipient_id, subject, body, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (g.user["id"], student_id, subject[:160], body[:2000], now_ist_iso()),
    )
    create_notification(
        db,
        student_id,
        "message",
        f"Message from Mentor: {subject[:80]}",
        body[:180],
        dedupe_key=f"msg:{cur.lastrowid}:{student_id}",
        link_url="/announcements",
    )
    log_audit(
        db,
        g.user["id"],
        "ADMIN",
        "mentor_message_sent",
        "message",
        f"Sent private academic message to student id={student_id}.",
        cur.lastrowid,
        request.remote_addr,
    )
    db.commit()
    flash("Private academic message sent.", "success")
    return redirect(url_for("admin.student_detail", student_id=student_id))


# ---------------------------------------------------------------------------
# 3. Institutional Subject Management
# ---------------------------------------------------------------------------

@admin_bp.route("/subjects")
@admin_required
def subjects() -> Any:
    db = database.get_db()
    status_filter = (request.args.get("status") or "Active").strip()
    if status_filter not in ("Active", "Archived", "All"):
        status_filter = "Active"

    where = "" if status_filter == "All" else "WHERE s.status = ?"
    params = () if status_filter == "All" else (status_filter,)
    rows = db.execute(
        f"""
        SELECT s.*,
               (SELECT COUNT(*) FROM subject_enrollments se WHERE se.subject_id = s.id AND se.status = 'Active') AS enrolled_count,
               (SELECT COUNT(*) FROM official_assignments oa WHERE oa.subject_id = s.id AND oa.status != 'Archived') AS assignment_count
        FROM academic_subjects s
        {where}
        ORDER BY s.status ASC, LOWER(s.name) ASC
        """,
        params,
    ).fetchall()

    students_list = db.execute(
        "SELECT id, name, usn, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name)"
    ).fetchall()
    departments = sorted({s["department"] for s in students_list if s["department"]})
    sections = sorted({s["section"] for s in students_list if s["section"]})

    edit_id_raw = (request.args.get("edit") or "").strip()
    edit_subject = None
    if edit_id_raw.isdigit():
        edit_subject = db.execute("SELECT * FROM academic_subjects WHERE id = ?", (int(edit_id_raw),)).fetchone()

    return render_template(
        "admin/subjects.html",
        subjects=rows,
        status_filter=status_filter,
        students_list=students_list,
        departments=departments,
        sections=sections,
        colors=SUBJECT_COLORS,
        icons=SUBJECT_ICONS,
        edit_subject=edit_subject,
    )


@admin_bp.route("/subjects/create", methods=["POST"])
@admin_required
def create_subject() -> Any:
    db = database.get_db()
    name = (request.form.get("name") or "").strip()
    code = (request.form.get("code") or "").strip().upper()
    description = (request.form.get("description") or "").strip()
    semester_raw = (request.form.get("semester") or "").strip()
    department = (request.form.get("department") or "").strip()
    section = (request.form.get("section") or "").strip()
    academic_year = (request.form.get("academic_year") or "").strip()
    color = (request.form.get("color") or "#C9A44C").strip()
    icon = (request.form.get("icon") or "book").strip()

    if not name or not code:
        flash("Subject name and subject code are required.", "error")
        return redirect(url_for("admin.subjects"))
    if color not in SUBJECT_COLORS:
        color = "#C9A44C"
    if icon not in SUBJECT_ICONS:
        icon = "book"
    semester: Optional[int] = None
    if semester_raw:
        try:
            semester = int(semester_raw)
            if not (1 <= semester <= 12):
                raise ValueError
        except ValueError:
            flash("Semester must be between 1 and 12.", "error")
            return redirect(url_for("admin.subjects"))

    try:
        cur = db.execute(
            """
            INSERT INTO academic_subjects
                (name, code, description, semester, department, section, academic_year,
                 color, icon, status, created_by, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Active', ?, ?, ?)
            """,
            (
                name[:120],
                code[:30],
                description[:1000] or None,
                semester,
                department[:80] or None,
                section[:20] or None,
                academic_year[:20] or None,
                color,
                icon,
                g.user["id"],
                now_ist_iso(),
                now_ist_iso(),
            ),
        )
        sid = int(cur.lastrowid)
        # Optional auto-enrollment during creation
        if request.form.get("enroll_now") == "1":
            targets = _resolve_target_students(db, request.form)
            enroll_students(db, sid, targets, g.user["id"])

        log_audit(
            db,
            g.user["id"],
            "ADMIN",
            "subject_created",
            "academic_subject",
            f"Created official subject '{name}' ({code}).",
            sid,
            request.remote_addr,
        )
        db.commit()
        flash(f"Subject '{name}' ({code}) created.", "success")
    except sqlite3.IntegrityError:
        flash(f"A subject with code '{code}' already exists for that academic year.", "error")
    return redirect(url_for("admin.subjects"))


@admin_bp.route("/subjects/<int:subject_id>/edit", methods=["POST"])
@admin_required
def edit_subject(subject_id: int) -> Any:
    db = database.get_db()
    subj = db.execute("SELECT * FROM academic_subjects WHERE id = ?", (subject_id,)).fetchone()
    if subj is None:
        abort(404)
    name = (request.form.get("name") or "").strip()
    code = (request.form.get("code") or "").strip().upper()
    description = (request.form.get("description") or "").strip()
    semester_raw = (request.form.get("semester") or "").strip()
    department = (request.form.get("department") or "").strip()
    section = (request.form.get("section") or "").strip()
    academic_year = (request.form.get("academic_year") or "").strip()
    color = (request.form.get("color") or subj["color"]).strip()
    icon = (request.form.get("icon") or subj["icon"]).strip()
    if not name or not code:
        flash("Subject name and code are required.", "error")
        return redirect(url_for("admin.subjects", edit=subject_id))
    semester = int(semester_raw) if semester_raw.isdigit() and 1 <= int(semester_raw) <= 12 else None
    try:
        db.execute(
            """
            UPDATE academic_subjects
            SET name = ?, code = ?, description = ?, semester = ?, department = ?,
                section = ?, academic_year = ?, color = ?, icon = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                name[:120],
                code[:30],
                description[:1000] or None,
                semester,
                department[:80] or None,
                section[:20] or None,
                academic_year[:20] or None,
                color if color in SUBJECT_COLORS else "#C9A44C",
                icon if icon in SUBJECT_ICONS else "book",
                now_ist_iso(),
                subject_id,
            ),
        )
        log_audit(
            db, g.user["id"], "ADMIN", "subject_updated", "academic_subject",
            f"Updated official subject '{name}' ({code}).", subject_id, request.remote_addr,
        )
        db.commit()
        flash("Subject updated.", "success")
    except sqlite3.IntegrityError:
        flash("Another subject already uses that code and academic year.", "error")
    return redirect(url_for("admin.subjects"))


@admin_bp.route("/subjects/<int:subject_id>/toggle-archive", methods=["POST"])
@admin_required
def toggle_archive_subject(subject_id: int) -> Any:
    db = database.get_db()
    subj = db.execute("SELECT id, name, status FROM academic_subjects WHERE id = ?", (subject_id,)).fetchone()
    if subj is None:
        abort(404)
    new_status = "Archived" if subj["status"] == "Active" else "Active"
    db.execute(
        "UPDATE academic_subjects SET status = ?, updated_at = ? WHERE id = ?",
        (new_status, now_ist_iso(), subject_id),
    )
    log_audit(
        db, g.user["id"], "ADMIN", f"subject_{new_status.lower()}", "academic_subject",
        f"Marked subject '{subj['name']}' as {new_status}.", subject_id, request.remote_addr,
    )
    db.commit()
    flash(f"Subject '{subj['name']}' is now {new_status}.", "success")
    return redirect(url_for("admin.subjects"))


@admin_bp.route("/subjects/<int:subject_id>/enroll", methods=["POST"])
@admin_required
def enroll_subject(subject_id: int) -> Any:
    db = database.get_db()
    subj = db.execute("SELECT id, name FROM academic_subjects WHERE id = ?", (subject_id,)).fetchone()
    if subj is None:
        abort(404)
    targets = _resolve_target_students(db, request.form)
    if not targets:
        flash("No matching active students found for the selected target.", "error")
        return redirect(url_for("admin.subjects"))
    changed = enroll_students(db, subject_id, targets, g.user["id"])
    log_audit(
        db, g.user["id"], "ADMIN", "enrollment_bulk", "enrollment",
        f"Enrolled {changed} student(s) in '{subj['name']}'.", subject_id, request.remote_addr,
    )
    db.commit()
    flash(f"Enrolled {changed} new/returning student(s) in '{subj['name']}'.", "success")
    return redirect(url_for("admin.subjects"))


# ---------------------------------------------------------------------------
# 4. Official Assignment Management
# ---------------------------------------------------------------------------

@admin_bp.route("/assignments")
@admin_required
def assignments() -> Any:
    db = database.get_db()
    status_filter = (request.args.get("status") or "All").strip()
    subject_filter = (request.args.get("subject_id") or "").strip()
    deadline_filter = (request.args.get("deadline") or "").strip()
    today_str = today_ist().isoformat()

    clauses = []
    params: list[Any] = []
    if status_filter in ("Draft", "Published", "Archived"):
        clauses.append("oa.status = ?")
        params.append(status_filter)
    if subject_filter.isdigit():
        clauses.append("oa.subject_id = ?")
        params.append(int(subject_filter))
    if deadline_filter == "upcoming":
        clauses.append("oa.status = 'Published' AND oa.deadline_date >= ?")
        params.append(today_str)
    elif deadline_filter == "overdue":
        clauses.append("oa.status = 'Published' AND oa.deadline_date < ?")
        params.append(today_str)

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT oa.*, s.name AS subject_name, s.code AS subject_code, s.color AS subject_color,
               (SELECT COUNT(*) FROM assignment_recipients ar WHERE ar.assignment_id = oa.id) AS recipient_count,
               (SELECT COUNT(DISTINCT sub.student_id) FROM submissions sub
                WHERE sub.assignment_id = oa.id AND sub.evaluation_status != 'Returned for Revision') AS submitted_count,
               (SELECT COUNT(*) FROM submissions sub
                WHERE sub.assignment_id = oa.id AND sub.evaluation_status IN ('Submitted','Under Review')) AS pending_eval_count
        FROM official_assignments oa
        JOIN academic_subjects s ON s.id = oa.subject_id
        {where}
        ORDER BY
            CASE oa.status WHEN 'Published' THEN 1 WHEN 'Draft' THEN 2 ELSE 3 END,
            oa.deadline_date DESC, oa.id DESC
        """,
        params,
    ).fetchall()

    subjects_list = db.execute("SELECT id, name, code FROM academic_subjects WHERE status = 'Active' ORDER BY LOWER(name)").fetchall()
    return render_template(
        "admin/assignments.html",
        assignments=rows,
        subjects=subjects_list,
        filters={"status": status_filter, "subject_id": subject_filter, "deadline": deadline_filter},
    )


@admin_bp.route("/assignments/create", methods=["GET", "POST"])
@admin_required
def create_assignment() -> Any:
    db = database.get_db()
    subjects_list = db.execute("SELECT id, name, code FROM academic_subjects WHERE status = 'Active' ORDER BY LOWER(name)").fetchall()
    students_list = db.execute(
        "SELECT id, name, usn, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name)"
    ).fetchall()

    if request.method == "POST":
        return _save_assignment_form(db, None, subjects_list, students_list)

    return render_template(
        "admin/assignment_form.html",
        mode="create",
        assignment=None,
        subjects=subjects_list,
        students_list=students_list,
        today_iso=today_ist().isoformat(),
    )


@admin_bp.route("/assignments/<int:assignment_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_assignment(assignment_id: int) -> Any:
    db = database.get_db()
    assignment = db.execute("SELECT * FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if assignment is None:
        abort(404)
    subjects_list = db.execute("SELECT id, name, code FROM academic_subjects ORDER BY LOWER(name)").fetchall()
    students_list = db.execute(
        "SELECT id, name, usn, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name)"
    ).fetchall()

    if request.method == "POST":
        return _save_assignment_form(db, assignment, subjects_list, students_list)

    return render_template(
        "admin/assignment_form.html",
        mode="edit",
        assignment=assignment,
        subjects=subjects_list,
        students_list=students_list,
        today_iso=today_ist().isoformat(),
    )


def _save_assignment_form(
    db: sqlite3.Connection,
    existing: Optional[sqlite3.Row],
    subjects_list: list[sqlite3.Row],
    students_list: list[sqlite3.Row],
) -> Any:
    title = (request.form.get("title") or "").strip()
    subject_raw = (request.form.get("subject_id") or "").strip()
    description = (request.form.get("description") or "").strip()
    instructions = (request.form.get("instructions") or "").strip()
    reference_material = (request.form.get("reference_material") or "").strip()
    priority = (request.form.get("priority") or "Medium").strip()
    assigned_date = (request.form.get("assigned_date") or today_ist().isoformat()).strip()
    deadline_date = (request.form.get("deadline_date") or "").strip()
    deadline_time = (request.form.get("deadline_time") or "23:59").strip() or "23:59"
    max_marks_raw = (request.form.get("max_marks") or "100").strip()
    est_raw = (request.form.get("estimated_minutes") or "60").strip()
    allow_late = 1 if request.form.get("allow_late") == "1" else 0
    allow_resub = 1 if request.form.get("allow_resubmission") == "1" else 0
    action = (request.form.get("action") or "draft").strip()
    status = "Published" if action == "publish" else (existing["status"] if existing and action == "keep" else "Draft")

    errors = []
    if not title or len(title) > 160:
        errors.append("Assignment title is required (max 160 chars).")
    if not subject_raw.isdigit():
        errors.append("Please select a valid subject.")
    try:
        date.fromisoformat(assigned_date)
    except ValueError:
        errors.append("Assigned date must be YYYY-MM-DD.")
    try:
        date.fromisoformat(deadline_date)
    except ValueError:
        errors.append("Deadline date must be YYYY-MM-DD.")
    try:
        max_marks = float(max_marks_raw)
        if not (0 < max_marks <= 1000):
            raise ValueError
    except ValueError:
        max_marks = 100.0
        errors.append("Maximum marks must be between 1 and 1000.")
    try:
        est_minutes = max(0, min(6000, int(est_raw or "60")))
    except ValueError:
        est_minutes = 60
        errors.append("Estimated minutes must be a whole number.")
    if priority not in ("Low", "Medium", "High"):
        priority = "Medium"

    # Optional mentor reference file upload
    att_orig = existing["attachment_original_name"] if existing else None
    att_stored = existing["attachment_stored_name"] if existing else None
    old_att_to_cleanup: Optional[str] = None
    att_size = existing["attachment_file_size"] if existing else None
    att_ctype = existing["attachment_content_type"] if existing else None

    file_obj = request.files.get("attachment")
    if file_obj and file_obj.filename:
        raw_bytes = file_obj.read()
        ok, ext, err = validate_document_upload(
            file_obj.filename,
            raw_bytes,
            current_app.config["ALLOWED_SUBMISSION_EXTENSIONS"],
            current_app.config["MAX_CONTENT_LENGTH"],
        )
        if not ok:
            errors.append(err)
        else:
            stored = f"{uuid.uuid4().hex}.{ext}"
            target = _safe_folder_path("MATERIALS_FOLDER", stored)
            target.write_bytes(raw_bytes)
            if existing and existing["attachment_stored_name"] and existing["attachment_stored_name"] != stored:
                old_att_to_cleanup = existing["attachment_stored_name"]
            att_orig = safe_original_filename(file_obj.filename)
            att_stored = stored
            att_size = len(raw_bytes)
            att_ctype = mimetypes.guess_type(att_orig)[0] or "application/octet-stream"

    if errors:
        for e in errors:
            flash(e, "error")
        return render_template(
            "admin/assignment_form.html",
            mode="edit" if existing else "create",
            assignment=existing,
            subjects=subjects_list,
            students_list=students_list,
            today_iso=today_ist().isoformat(),
        )

    subject_id = int(subject_raw)
    ts = now_ist_iso()

    if existing is None:
        cur = db.execute(
            """
            INSERT INTO official_assignments (
                subject_id, created_by, title, description, instructions, reference_material,
                attachment_original_name, attachment_stored_name, attachment_file_size, attachment_content_type,
                priority, assigned_date, deadline_date, deadline_time, max_marks, estimated_minutes,
                allow_late, allow_resubmission, status, published_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                subject_id, g.user["id"], title, description or None, instructions or None,
                reference_material or None, att_orig, att_stored, att_size, att_ctype,
                priority, assigned_date, deadline_date, deadline_time[:5], max_marks, est_minutes,
                allow_late, allow_resub, status, (ts if status == "Published" else None), ts, ts,
            ),
        )
        aid = int(cur.lastrowid)
        log_audit(
            db, g.user["id"], "ADMIN",
            "assignment_published" if status == "Published" else "assignment_draft_created",
            "official_assignment",
            f"Created {status.lower()} official assignment '{title}'.", aid, request.remote_addr,
        )
    else:
        aid = int(existing["id"])
        published_at = existing["published_at"] or (ts if status == "Published" else None)
        db.execute(
            """
            UPDATE official_assignments SET
                subject_id = ?, title = ?, description = ?, instructions = ?, reference_material = ?,
                attachment_original_name = ?, attachment_stored_name = ?, attachment_file_size = ?, attachment_content_type = ?,
                priority = ?, assigned_date = ?, deadline_date = ?, deadline_time = ?, max_marks = ?, estimated_minutes = ?,
                allow_late = ?, allow_resubmission = ?, status = ?, published_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                subject_id, title, description or None, instructions or None, reference_material or None,
                att_orig, att_stored, att_size, att_ctype,
                priority, assigned_date, deadline_date, deadline_time[:5], max_marks, est_minutes,
                allow_late, allow_resub, status, published_at, ts, aid,
            ),
        )
        log_audit(
            db, g.user["id"], "ADMIN", "assignment_updated", "official_assignment",
            f"Updated official assignment '{title}' (status={status}).", aid, request.remote_addr,
        )

    # Distribute to target students when publishing
    if status == "Published":
        target_mode = (request.form.get("target_mode") or "enrolled").strip()
        if target_mode == "enrolled":
            t_rows = db.execute(
                "SELECT student_id FROM subject_enrollments WHERE subject_id = ? AND status = 'Active'",
                (subject_id,),
            ).fetchall()
            targets = [int(r["student_id"]) for r in t_rows]
        else:
            targets = _resolve_target_students(db, request.form)
            # Ensure target students are enrolled in the subject too? Keep explicit.
        if targets:
            distribute_official_assignment(db, aid, targets, notify=True)

    db.commit()
    if old_att_to_cleanup:
        try:
            old_path = _safe_folder_path("MATERIALS_FOLDER", old_att_to_cleanup)
            if old_path.is_file():
                old_path.unlink()
        except Exception:
            pass
    flash(
        f"Assignment '{title}' {'published and distributed!' if status == 'Published' else 'saved.'}",
        "success",
    )
    return redirect(url_for("admin.assignment_detail", assignment_id=aid))


@admin_bp.route("/assignments/<int:assignment_id>")
@admin_required
def assignment_detail(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute(
        """
        SELECT oa.*, s.name AS subject_name, s.code AS subject_code, s.color AS subject_color
        FROM official_assignments oa
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE oa.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if asg is None:
        abort(404)

    recipients = db.execute(
        """
        SELECT ar.*, u.name, u.usn, u.email, u.department, u.semester, u.section,
               COALESCE(ar.custom_deadline_date, ?) AS effective_deadline_date,
               COALESCE(ar.custom_deadline_time, ?) AS effective_deadline_time
        FROM assignment_recipients ar
        JOIN users u ON u.id = ar.student_id
        WHERE ar.assignment_id = ?
        ORDER BY LOWER(u.name) ASC
        """,
        (asg["deadline_date"], asg["deadline_time"], assignment_id),
    ).fetchall()

    rubrics = db.execute(
        "SELECT * FROM assignment_rubrics WHERE assignment_id = ? ORDER BY sort_order ASC, id ASC",
        (assignment_id,),
    ).fetchall()
    rubric_total = round(sum(float(rb["max_points"]) for rb in rubrics), 2)

    latest_map = get_latest_submission_map(db, assignment_id=assignment_id)
    rubric_scores_map: dict[int, dict[int, Any]] = {}
    sub_ids = [int(s["id"]) for s in latest_map.values()]
    if sub_ids:
        placeholders = ",".join("?" for _ in sub_ids)
        for sr in db.execute(
            f"SELECT * FROM submission_rubric_scores WHERE submission_id IN ({placeholders})",
            sub_ids,
        ).fetchall():
            rubric_scores_map.setdefault(int(sr["submission_id"]), {})[int(sr["rubric_id"])] = sr

    ref_now = now_ist()
    rows = []
    for r in recipients:
        sub = latest_map.get((assignment_id, int(r["student_id"])))
        past_dl = is_past_deadline(r["effective_deadline_date"], r["effective_deadline_time"], reference=ref_now)
        rows.append(
            {
                **dict(r),
                "submission": sub,
                "rubric_scores": rubric_scores_map.get(int(sub["id"]), {}) if sub else {},
                "is_overdue": past_dl and (sub is None or sub["evaluation_status"] == "Returned for Revision"),
            }
        )

    comments = db.execute(
        """
        SELECT c.*, u.name AS author_name, pu.name AS private_student_name
        FROM assignment_comments c
        JOIN users u ON u.id = c.author_id
        LEFT JOIN users pu ON pu.id = c.private_student_id
        WHERE c.assignment_id = ?
        ORDER BY c.is_pinned DESC, c.created_at ASC, c.id ASC
        """,
        (assignment_id,),
    ).fetchall()

    score_stats = compute_assignment_score_stats(rows, float(asg["max_marks"]))
    return render_template(
        "admin/assignment_detail.html",
        assignment=asg,
        recipients=rows,
        rubrics=rubrics,
        rubric_total=rubric_total,
        comments=comments,
        score_stats=score_stats,
        format_file_size=format_file_size,
    )


@admin_bp.route("/assignments/<int:assignment_id>/rubric/add", methods=["POST"])
@admin_required
def add_rubric_criterion(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT id, title FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    name = (request.form.get("criterion_name") or "").strip()[:120]
    desc = (request.form.get("description") or "").strip()[:400]
    try:
        pts = float(request.form.get("max_points") or "0")
        if pts <= 0 or pts > 1000:
            raise ValueError
    except ValueError:
        flash("Criterion points must be between 0.5 and 1000.", "error")
        return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))
    if not name:
        flash("Criterion name is required.", "error")
        return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))

    order_row = db.execute(
        "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM assignment_rubrics WHERE assignment_id = ?",
        (assignment_id,),
    ).fetchone()
    db.execute(
        """
        INSERT INTO assignment_rubrics (assignment_id, criterion_name, description, max_points, sort_order, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (assignment_id, name, desc or None, pts, int(order_row[0]), now_ist_iso()),
    )
    log_audit(
        db, g.user["id"], "ADMIN", "rubric_criterion_added", "official_assignment",
        f"Added rubric criterion '{name}' ({pts} pts) to assignment id={assignment_id}.",
        assignment_id, request.remote_addr,
    )
    db.commit()
    flash(f"Rubric criterion '{name}' added.", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/rubric/<int:rubric_id>/delete", methods=["POST"])
@admin_required
def delete_rubric_criterion(assignment_id: int, rubric_id: int) -> Any:
    db = database.get_db()
    row = db.execute(
        "SELECT id, criterion_name FROM assignment_rubrics WHERE id = ? AND assignment_id = ?",
        (rubric_id, assignment_id),
    ).fetchone()
    if row is None:
        abort(404)
    db.execute("DELETE FROM assignment_rubrics WHERE id = ? AND assignment_id = ?", (rubric_id, assignment_id))
    log_audit(
        db, g.user["id"], "ADMIN", "rubric_criterion_deleted", "official_assignment",
        f"Deleted rubric criterion '{row['criterion_name']}' from assignment id={assignment_id}.",
        assignment_id, request.remote_addr,
    )
    db.commit()
    flash("Rubric criterion removed.", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/comments", methods=["POST"])
@admin_required
def post_assignment_comment(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT id, title FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    body = (request.form.get("body") or "").strip()[:2000]
    if not body:
        flash("Comment message cannot be empty.", "error")
        return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))
    is_pinned = 1 if request.form.get("is_pinned") == "1" else 0
    priv_raw = (request.form.get("private_student_id") or "").strip()
    is_private = 0
    private_student_id: Optional[int] = None
    if priv_raw.isdigit():
        stu = db.execute("SELECT id FROM users WHERE id = ? AND role = 'STUDENT'", (int(priv_raw),)).fetchone()
        if stu is not None:
            is_private = 1
            private_student_id = int(stu["id"])

    cur = db.execute(
        """
        INSERT INTO assignment_comments
            (assignment_id, author_id, author_role, body, is_private, private_student_id, is_pinned, created_at)
        VALUES (?, ?, 'ADMIN', ?, ?, ?, ?, ?)
        """,
        (assignment_id, g.user["id"], body, is_private, private_student_id, is_pinned, now_ist_iso()),
    )
    if is_private and private_student_id:
        create_notification(
            db, private_student_id, "message",
            f"Mentor Reply: {asg['title']}",
            body[:180],
            dedupe_key=f"qa:{cur.lastrowid}:{private_student_id}",
            link_url=f"/my-assignments/{assignment_id}",
        )
    else:
        for r in db.execute("SELECT student_id FROM assignment_recipients WHERE assignment_id = ?", (assignment_id,)).fetchall():
            create_notification(
                db, int(r["student_id"]), "announcement",
                f"Mentor Note on {asg['title']}",
                body[:180],
                dedupe_key=f"qa:{cur.lastrowid}:{r['student_id']}",
                link_url=f"/my-assignments/{assignment_id}",
            )
    log_audit(
        db, g.user["id"], "ADMIN", "assignment_comment_posted", "official_assignment",
        f"Posted {'private' if is_private else 'class'} comment on assignment id={assignment_id}.",
        int(cur.lastrowid), request.remote_addr,
    )
    db.commit()
    flash("Comment posted.", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/comments/<int:comment_id>/pin", methods=["POST"])
@admin_required
def toggle_pin_comment(assignment_id: int, comment_id: int) -> Any:
    db = database.get_db()
    row = db.execute(
        "SELECT id, is_pinned FROM assignment_comments WHERE id = ? AND assignment_id = ?",
        (comment_id, assignment_id),
    ).fetchone()
    if row is None:
        abort(404)
    db.execute(
        "UPDATE assignment_comments SET is_pinned = ? WHERE id = ?",
        (0 if row["is_pinned"] else 1, comment_id),
    )
    db.commit()
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/comments/<int:comment_id>/delete", methods=["POST"])
@admin_required
def delete_assignment_comment(assignment_id: int, comment_id: int) -> Any:
    db = database.get_db()
    row = db.execute(
        "SELECT id FROM assignment_comments WHERE id = ? AND assignment_id = ?",
        (comment_id, assignment_id),
    ).fetchone()
    if row is None:
        abort(404)
    db.execute("DELETE FROM assignment_comments WHERE id = ?", (comment_id,))
    log_audit(
        db, g.user["id"], "ADMIN", "assignment_comment_deleted", "official_assignment",
        f"Deleted comment id={comment_id} on assignment id={assignment_id}.",
        comment_id, request.remote_addr,
    )
    db.commit()
    flash("Comment removed.", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/publish", methods=["POST"])
@admin_required
def publish_assignment(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT * FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    db.execute(
        "UPDATE official_assignments SET status = 'Published', published_at = COALESCE(published_at, ?), updated_at = ? WHERE id = ?",
        (now_ist_iso(), now_ist_iso(), assignment_id),
    )
    enrolled = [
        int(r["student_id"])
        for r in db.execute(
            "SELECT student_id FROM subject_enrollments WHERE subject_id = ? AND status = 'Active'",
            (asg["subject_id"],),
        ).fetchall()
    ]
    added = distribute_official_assignment(db, assignment_id, enrolled, notify=True)
    log_audit(
        db, g.user["id"], "ADMIN", "assignment_published", "official_assignment",
        f"Published '{asg['title']}' to {len(enrolled)} enrolled student(s).", assignment_id, request.remote_addr,
    )
    db.commit()
    flash(f"Assignment published to {len(enrolled)} enrolled student(s) ({added} newly notified).", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/extend-deadline", methods=["POST"])
@admin_required
def extend_deadline(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT * FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    new_date = (request.form.get("deadline_date") or "").strip()
    new_time = (request.form.get("deadline_time") or asg["deadline_time"] or "23:59").strip()[:5]
    try:
        date.fromisoformat(new_date)
    except ValueError:
        flash("Please enter a valid deadline date (YYYY-MM-DD).", "error")
        return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))

    old_dl = f"{asg['deadline_date']} {asg['deadline_time']}"
    db.execute(
        "UPDATE official_assignments SET deadline_date = ?, deadline_time = ?, updated_at = ? WHERE id = ?",
        (new_date, new_time, now_ist_iso(), assignment_id),
    )
    recipients = db.execute(
        "SELECT student_id FROM assignment_recipients WHERE assignment_id = ?", (assignment_id,)
    ).fetchall()
    for r in recipients:
        create_notification(
            db,
            int(r["student_id"]),
            "deadline_extended",
            f"Deadline Updated: {asg['title']}",
            f"New deadline: {new_date} at {new_time} IST (previously {old_dl} IST).",
            dedupe_key=f"dl_ext:{assignment_id}:{new_date}:{new_time}:{r['student_id']}",
            link_url=f"/my-assignments/{assignment_id}",
        )
    log_audit(
        db, g.user["id"], "ADMIN", "deadline_modified", "official_assignment",
        f"Changed deadline for '{asg['title']}' from {old_dl} to {new_date} {new_time} IST.",
        assignment_id, request.remote_addr,
    )
    db.commit()
    flash(f"Deadline updated to {new_date} at {new_time} IST and students notified.", "success")
    return redirect(url_for("admin.assignment_detail", assignment_id=assignment_id))


@admin_bp.route("/assignments/<int:assignment_id>/duplicate", methods=["POST"])
@admin_required
def duplicate_assignment(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT * FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    ts = now_ist_iso()
    cur = db.execute(
        """
        INSERT INTO official_assignments (
            subject_id, created_by, title, description, instructions, reference_material,
            priority, assigned_date, deadline_date, deadline_time, max_marks, estimated_minutes,
            allow_late, allow_resubmission, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Draft', ?, ?)
        """,
        (
            asg["subject_id"], g.user["id"], f"{asg['title']} (Copy)"[:160],
            asg["description"], asg["instructions"], asg["reference_material"],
            asg["priority"], today_ist().isoformat(), asg["deadline_date"], asg["deadline_time"],
            asg["max_marks"], asg["estimated_minutes"], asg["allow_late"], asg["allow_resubmission"],
            ts, ts,
        ),
    )
    db.commit()
    flash("Duplicated assignment as Draft.", "success")
    return redirect(url_for("admin.edit_assignment", assignment_id=cur.lastrowid))


@admin_bp.route("/assignments/<int:assignment_id>/archive", methods=["POST"])
@admin_required
def archive_assignment(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT id, title, status FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    new_status = "Archived" if asg["status"] != "Archived" else "Draft"
    db.execute(
        "UPDATE official_assignments SET status = ?, updated_at = ? WHERE id = ?",
        (new_status, now_ist_iso(), assignment_id),
    )
    log_audit(
        db, g.user["id"], "ADMIN", "assignment_archived", "official_assignment",
        f"Changed status of '{asg['title']}' to {new_status}.", assignment_id, request.remote_addr,
    )
    db.commit()
    flash(f"Assignment moved to {new_status}.", "success")
    return redirect(url_for("admin.assignments"))


@admin_bp.route("/assignments/<int:assignment_id>/material")
@admin_required
def download_material(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT attachment_original_name, attachment_stored_name, attachment_content_type FROM official_assignments WHERE id = ?", (assignment_id,)).fetchone()
    if asg is None or not asg["attachment_stored_name"]:
        abort(404)
    path = _safe_folder_path("MATERIALS_FOLDER", asg["attachment_stored_name"])
    if not path.is_file():
        abort(404)
    return send_file(
        path,
        as_attachment=True,
        download_name=sanitize_download_filename(asg["attachment_original_name"], "material"),
        mimetype=asg["attachment_content_type"] or "application/octet-stream",
    )


@admin_bp.route("/assignments/<int:assignment_id>/export-csv")
@admin_required
def export_assignment_csv(assignment_id: int) -> Any:
    db = database.get_db()
    asg = db.execute("SELECT oa.*, s.name AS subject_name, s.code AS subject_code FROM official_assignments oa JOIN academic_subjects s ON s.id = oa.subject_id WHERE oa.id = ?", (assignment_id,)).fetchone()
    if asg is None:
        abort(404)
    recipients = db.execute(
        """
        SELECT u.name, u.usn, u.email, u.department, u.semester, u.section, ar.progress_status, u.id AS student_id
        FROM assignment_recipients ar JOIN users u ON u.id = ar.student_id
        WHERE ar.assignment_id = ? ORDER BY LOWER(u.name)
        """,
        (assignment_id,),
    ).fetchall()
    latest_map = get_latest_submission_map(db, assignment_id=assignment_id)

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Assignment", "Subject", "Student Name", "USN", "Email", "Department", "Semester", "Section", "Progress", "Version", "Submitted At (IST)", "Late", "Evaluation Status", "Marks", "Max Marks", "Feedback"])
    for r in recipients:
        sub = latest_map.get((assignment_id, int(r["student_id"])))
        writer.writerow([
            csv_safe_cell(asg["title"]),
            csv_safe_cell(f"{asg['subject_name']} ({asg['subject_code']})"),
            csv_safe_cell(r["name"]),
            csv_safe_cell(r["usn"] or ""),
            csv_safe_cell(r["email"]),
            csv_safe_cell(r["department"] or ""),
            csv_safe_cell(r["semester"] or ""),
            csv_safe_cell(r["section"] or ""),
            csv_safe_cell(r["progress_status"]),
            csv_safe_cell(sub["version_number"] if sub else ""),
            csv_safe_cell(sub["submitted_at"] if sub else ""),
            csv_safe_cell("Yes" if (sub and sub["is_late"]) else ("No" if sub else "")),
            csv_safe_cell(sub["evaluation_status"] if sub else "Not Submitted"),
            csv_safe_cell(sub["marks"] if (sub and sub["marks"] is not None) else ""),
            csv_safe_cell(asg["max_marks"]),
            csv_safe_cell(sub["feedback"] if (sub and sub["feedback"]) else ""),
        ])
    log_audit(
        db, g.user["id"], "ADMIN", "assignment_csv_exported", "official_assignment",
        f"Exported submission report CSV for '{asg['title']}' ({len(recipients)} row(s)).",
        assignment_id, request.remote_addr,
    )
    db.commit()
    filename = f"submission_report_{assignment_id}.csv"
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------------------
# 5. Submissions & Evaluation
# ---------------------------------------------------------------------------

@admin_bp.route("/submissions")
@admin_required
def submissions() -> Any:
    db = database.get_db()
    status_filter = (request.args.get("status") or "All").strip()
    late_filter = (request.args.get("late") or "").strip()
    assignment_filter = (request.args.get("assignment_id") or "").strip()
    subject_filter = (request.args.get("subject_id") or "").strip()
    q = (request.args.get("q") or "").strip()

    clauses = []
    params: list[Any] = []
    if status_filter in ("Submitted", "Under Review", "Evaluated", "Returned for Revision"):
        clauses.append("sub.evaluation_status = ?")
        params.append(status_filter)
    elif status_filter == "awaiting":
        clauses.append("sub.evaluation_status IN ('Submitted', 'Under Review')")
    if late_filter == "1":
        clauses.append("sub.is_late = 1")
    if assignment_filter.isdigit():
        clauses.append("sub.assignment_id = ?")
        params.append(int(assignment_filter))
    if subject_filter.isdigit():
        clauses.append("oa.subject_id = ?")
        params.append(int(subject_filter))
    if q:
        like = f"%{escape_like(q)}%"
        clauses.append(
            "(u.name LIKE ? ESCAPE '\\' OR COALESCE(u.usn,'') LIKE ? ESCAPE '\\' "
            "OR oa.title LIKE ? ESCAPE '\\' OR sub.original_filename LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like, like])

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT sub.*, u.name AS student_name, u.usn AS student_usn, u.email AS student_email,
               oa.title AS assignment_title, oa.max_marks, oa.deadline_date, oa.deadline_time,
               s.name AS subject_name, s.code AS subject_code
        FROM submissions sub
        JOIN users u ON u.id = sub.student_id
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        {where}
        ORDER BY
            CASE sub.evaluation_status WHEN 'Submitted' THEN 1 WHEN 'Under Review' THEN 2 WHEN 'Returned for Revision' THEN 3 ELSE 4 END,
            sub.submitted_at DESC, sub.id DESC
        """,
        params,
    ).fetchall()

    assignments_list = db.execute("SELECT id, title FROM official_assignments ORDER BY created_at DESC").fetchall()
    subjects_list = db.execute("SELECT id, name, code FROM academic_subjects ORDER BY LOWER(name)").fetchall()
    return render_template(
        "admin/submissions.html",
        submissions=rows,
        assignments=assignments_list,
        subjects=subjects_list,
        filters={"status": status_filter, "late": late_filter, "assignment_id": assignment_filter, "subject_id": subject_filter, "q": q},
        format_file_size=format_file_size,
        format_ist_display=format_ist_display,
    )


@admin_bp.route("/submissions/export-csv")
@admin_required
def export_submissions_csv() -> Any:
    """Export submissions queue as formula-safe CSV (audit logged)."""
    db = database.get_db()
    rows = db.execute(
        """
        SELECT sub.*, u.name AS student_name, u.usn AS student_usn, u.email AS student_email,
               oa.title AS assignment_title, oa.max_marks, s.name AS subject_name, s.code AS subject_code
        FROM submissions sub
        JOIN users u ON u.id = sub.student_id
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        ORDER BY sub.submitted_at DESC, sub.id DESC
        """
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Submission ID", "Student", "USN", "Subject", "Assignment",
        "Version", "Filename", "SHA-256", "Submitted (IST)", "Late",
        "Status", "Marks", "Max Marks", "Feedback",
    ])
    for r in rows:
        writer.writerow([
            csv_safe_cell(r["id"]),
            csv_safe_cell(r["student_name"]),
            csv_safe_cell(r["student_usn"] or ""),
            csv_safe_cell(f"{r['subject_name']} ({r['subject_code']})"),
            csv_safe_cell(r["assignment_title"]),
            csv_safe_cell(r["version_number"]),
            csv_safe_cell(r["original_filename"]),
            csv_safe_cell(r["sha256_hash"] or ""),
            csv_safe_cell(r["submitted_at"]),
            csv_safe_cell("Yes" if r["is_late"] else "No"),
            csv_safe_cell(r["evaluation_status"]),
            csv_safe_cell(r["marks"] if r["marks"] is not None else ""),
            csv_safe_cell(r["max_marks"]),
            csv_safe_cell(r["feedback"] or ""),
        ])
    log_audit(
        db, g.user["id"], "ADMIN", "submissions_csv_exported", "submission",
        f"Exported submissions CSV ({len(rows)} row(s)).", None, request.remote_addr,
    )
    db.commit()
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="submissions_export.csv"'},
    )


@admin_bp.route("/submissions/bulk-evaluate", methods=["POST"])
@admin_required
def bulk_evaluate_submissions() -> Any:
    """Batch-transition selected submissions to Under Review or Returned for Revision."""
    db = database.get_db()
    target_status = (request.form.get("bulk_status") or "").strip()
    if target_status not in ("Under Review", "Returned for Revision"):
        flash("Select a valid bulk action (Under Review or Returned for Revision).", "error")
        return redirect(url_for("admin.submissions"))
    raw_ids = request.form.getlist("submission_ids")
    ids = sorted({int(x) for x in raw_ids if str(x).isdigit()})
    if not ids:
        flash("Select at least one submission first.", "error")
        return redirect(url_for("admin.submissions"))
    feedback = (request.form.get("bulk_feedback") or "").strip()[:2000]
    ts = now_ist_iso()
    updated = 0
    for sid in ids:
        sub = db.execute(
            """
            SELECT sub.id, sub.student_id, sub.assignment_id, oa.title AS assignment_title
            FROM submissions sub JOIN official_assignments oa ON oa.id = sub.assignment_id
            WHERE sub.id = ?
            """,
            (sid,),
        ).fetchone()
        if sub is None:
            continue
        db.execute(
            """
            UPDATE submissions
            SET evaluation_status = ?, feedback = COALESCE(NULLIF(?, ''), feedback),
                evaluated_by = ?, evaluated_at = ?
            WHERE id = ?
            """,
            (target_status, feedback, g.user["id"], ts, sid),
        )
        db.execute(
            "UPDATE assignment_recipients SET progress_status = ?, updated_at = ? WHERE assignment_id = ? AND student_id = ?",
            (target_status, ts, sub["assignment_id"], sub["student_id"]),
        )
        if target_status == "Returned for Revision":
            create_notification(
                db, int(sub["student_id"]), "revision",
                f"Revision Requested: {sub['assignment_title']}",
                feedback[:180] or "Your mentor returned this submission for revision.",
                dedupe_key=f"rev:{sid}:{ts}",
                link_url=f"/my-assignments/{sub['assignment_id']}",
            )
        updated += 1
    if updated:
        log_audit(
            db, g.user["id"], "ADMIN", "submissions_bulk_evaluated", "submission",
            f"Bulk updated {updated} submission(s) to {target_status}.", None, request.remote_addr,
        )
        db.commit()
        flash(f"Updated {updated} submission(s) to {target_status}.", "success")
    else:
        flash("No matching submissions found.", "error")
    return redirect(url_for("admin.submissions"))


@admin_bp.route("/submissions/<int:submission_id>/download")
@admin_required
def download_submission(submission_id: int) -> Any:
    db = database.get_db()
    sub = db.execute("SELECT * FROM submissions WHERE id = ?", (submission_id,)).fetchone()
    if sub is None:
        abort(404)
    path = _safe_folder_path("SUBMISSIONS_FOLDER", sub["stored_filename"])
    if not path.is_file():
        abort(404)
    return send_file(
        path,
        as_attachment=True,
        download_name=sanitize_download_filename(sub["original_filename"], "submission"),
        mimetype=sub["content_type"] or "application/octet-stream",
    )


@admin_bp.route("/submissions/<int:submission_id>/evaluate", methods=["POST"])
@admin_required
def evaluate_submission(submission_id: int) -> Any:
    db = database.get_db()
    sub = db.execute(
        """
        SELECT sub.*, oa.title AS assignment_title, oa.max_marks
        FROM submissions sub
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        WHERE sub.id = ?
        """,
        (submission_id,),
    ).fetchone()
    if sub is None:
        abort(404)

    eval_status = (request.form.get("evaluation_status") or "Evaluated").strip()
    if eval_status not in ("Under Review", "Evaluated", "Returned for Revision"):
        flash("Invalid evaluation status.", "error")
        return redirect(url_for("admin.submissions"))

    marks_raw = (request.form.get("marks") or "").strip()
    feedback = (request.form.get("feedback") or "").strip()
    marks_val: Optional[float] = None
    rubrics = db.execute(
        "SELECT id, max_points FROM assignment_rubrics WHERE assignment_id = ? ORDER BY sort_order ASC, id ASC",
        (sub["assignment_id"],),
    ).fetchall()
    rubric_entries: list[tuple[int, float, Optional[str]]] = []
    if rubrics:
        for rb in rubrics:
            raw_sc = (request.form.get(f"rubric_score_{rb['id']}") or "").strip()
            if raw_sc != "":
                try:
                    sc = float(raw_sc)
                    if sc < 0 or sc > float(rb["max_points"]):
                        flash(f"Rubric score must be between 0 and {rb['max_points']}.", "error")
                        return redirect(validate_internal_redirect(request.form.get("next_url", ""), "/admin/") or url_for("admin.submissions"))
                    rnote = (request.form.get(f"rubric_note_{rb['id']}") or "").strip()[:300] or None
                    rubric_entries.append((int(rb["id"]), sc, rnote))
                except ValueError:
                    flash("Rubric scores must be valid numbers.", "error")
                    return redirect(validate_internal_redirect(request.form.get("next_url", ""), "/admin/") or url_for("admin.submissions"))

    if rubric_entries:
        marks_val = round(min(float(sub["max_marks"]), sum(sc for _, sc, _ in rubric_entries)), 2)
    elif eval_status == "Evaluated":
        try:
            marks_val = float(marks_raw)
            if marks_val < 0 or marks_val > float(sub["max_marks"]):
                raise ValueError
        except ValueError:
            flash(f"Marks must be between 0 and {sub['max_marks']}.", "error")
            return redirect(url_for("admin.submissions"))
    elif marks_raw:
        try:
            marks_val = float(marks_raw)
            if marks_val < 0 or marks_val > float(sub["max_marks"]):
                marks_val = None
        except ValueError:
            marks_val = None

    ts = now_ist_iso()
    for rb_id, sc, rnote in rubric_entries:
        db.execute(
            """
            INSERT INTO submission_rubric_scores (submission_id, rubric_id, score, comment, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(submission_id, rubric_id) DO UPDATE SET
                score = excluded.score, comment = excluded.comment, updated_at = excluded.updated_at
            """,
            (submission_id, rb_id, sc, rnote, ts),
        )
    db.execute(
        """
        UPDATE submissions
        SET evaluation_status = ?, marks = ?, feedback = ?, evaluated_by = ?, evaluated_at = ?
        WHERE id = ?
        """,
        (eval_status, marks_val, feedback[:2000] or None, g.user["id"], ts, submission_id),
    )
    db.execute(
        """
        UPDATE assignment_recipients
        SET progress_status = ?, updated_at = ?
        WHERE assignment_id = ? AND student_id = ?
        """,
        (eval_status, ts, sub["assignment_id"], sub["student_id"]),
    )

    if eval_status == "Evaluated":
        create_notification(
            db,
            int(sub["student_id"]),
            "evaluation",
            f"Evaluated: {sub['assignment_title']}",
            f"Marks: {marks_val}/{sub['max_marks']}. " + (feedback[:120] if feedback else "Feedback available."),
            dedupe_key=f"eval:{submission_id}:{ts}",
            link_url=f"/my-assignments/{sub['assignment_id']}",
        )
    elif eval_status == "Returned for Revision":
        create_notification(
            db,
            int(sub["student_id"]),
            "revision",
            f"Revision Requested: {sub['assignment_title']}",
            feedback[:180] or "Your mentor returned this submission for revision.",
            dedupe_key=f"rev:{submission_id}:{ts}",
            link_url=f"/my-assignments/{sub['assignment_id']}",
        )

    log_audit(
        db, g.user["id"], "ADMIN", f"submission_{eval_status.lower().replace(' ', '_')}", "submission",
        f"Updated submission id={submission_id} for assignment '{sub['assignment_title']}' to {eval_status}.",
        submission_id, request.remote_addr,
    )
    db.commit()
    flash(f"Submission marked as {eval_status}.", "success")
    next_url = validate_internal_redirect(request.form.get("next_url", ""), required_prefix="/admin/")
    if next_url:
        return redirect(next_url)
    return redirect(url_for("admin.submissions"))


# ---------------------------------------------------------------------------
# 6. Announcements
# ---------------------------------------------------------------------------

@admin_bp.route("/announcements", methods=["GET", "POST"])
@admin_required
def announcements() -> Any:
    db = database.get_db()
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        body = (request.form.get("body") or "").strip()
        priority = (request.form.get("priority") or "Normal").strip()
        target_mode = (request.form.get("target_mode") or "all").strip()
        is_pinned = 1 if request.form.get("is_pinned") == "1" else 0
        if not title or not body:
            flash("Announcement title and message are required.", "error")
            return redirect(url_for("admin.announcements"))
        if priority not in ("Normal", "Important", "Urgent"):
            priority = "Normal"
        if target_mode not in ("all", "department", "semester", "section", "selected"):
            target_mode = "all"

        dept = (request.form.get("target_department") or "").strip() or None
        sem_raw = (request.form.get("target_semester") or "").strip()
        sem = int(sem_raw) if sem_raw.isdigit() else None
        sec = (request.form.get("target_section") or "").strip() or None

        cur = db.execute(
            """
            INSERT INTO announcements
                (created_by, title, body, priority, target_type, target_department,
                 target_semester, target_section, is_pinned, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Published', ?, ?)
            """,
            (g.user["id"], title[:160], body[:3000], priority, target_mode, dept, sem, sec, is_pinned, now_ist_iso(), now_ist_iso()),
        )
        ann_id = int(cur.lastrowid)
        targets = _resolve_target_students(db, request.form)
        for sid in targets:
            db.execute(
                "INSERT OR IGNORE INTO announcement_recipients (announcement_id, user_id) VALUES (?, ?)",
                (ann_id, sid),
            )
            create_notification(
                db, sid, "announcement",
                f"Announcement: {title[:90]}",
                body[:180],
                dedupe_key=f"ann:{ann_id}:{sid}",
                link_url="/announcements",
            )
        log_audit(
            db, g.user["id"], "ADMIN", "announcement_published", "announcement",
            f"Published announcement '{title}' to {len(targets)} student(s).", ann_id, request.remote_addr,
        )
        db.commit()
        flash(f"Announcement published to {len(targets)} student(s).", "success")
        return redirect(url_for("admin.announcements"))

    rows = db.execute(
        """
        SELECT a.*,
               (SELECT COUNT(*) FROM announcement_recipients ar WHERE ar.announcement_id = a.id) AS recipient_count,
               (SELECT COUNT(*) FROM announcement_recipients ar WHERE ar.announcement_id = a.id AND ar.is_read = 1) AS read_count
        FROM announcements a
        ORDER BY a.is_pinned DESC, a.created_at DESC, a.id DESC
        """
    ).fetchall()
    students_list = db.execute("SELECT id, name, usn, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name)").fetchall()
    departments = sorted({s["department"] for s in students_list if s["department"]})
    sections = sorted({s["section"] for s in students_list if s["section"]})
    return render_template("admin/announcements.html", announcements=rows, students_list=students_list, departments=departments, sections=sections)


@admin_bp.route("/announcements/<int:ann_id>/toggle-pin", methods=["POST"])
@admin_required
def toggle_pin_announcement(ann_id: int) -> Any:
    db = database.get_db()
    row = db.execute("SELECT id, title, is_pinned FROM announcements WHERE id = ?", (ann_id,)).fetchone()
    if row is None:
        abort(404)
    new_pin = 0 if row["is_pinned"] else 1
    db.execute("UPDATE announcements SET is_pinned = ?, updated_at = ? WHERE id = ?", (new_pin, now_ist_iso(), ann_id))
    log_audit(
        db, g.user["id"], "ADMIN", "announcement_pinned" if new_pin else "announcement_unpinned",
        "announcement", f"{'Pinned' if new_pin else 'Unpinned'} announcement '{row['title']}'.",
        ann_id, request.remote_addr,
    )
    db.commit()
    return redirect(url_for("admin.announcements"))


@admin_bp.route("/announcements/<int:ann_id>/archive", methods=["POST"])
@admin_required
def archive_announcement(ann_id: int) -> Any:
    db = database.get_db()
    row = db.execute("SELECT id, title FROM announcements WHERE id = ?", (ann_id,)).fetchone()
    if row is None:
        abort(404)
    db.execute("UPDATE announcements SET status = 'Archived', updated_at = ? WHERE id = ?", (now_ist_iso(), ann_id))
    log_audit(
        db, g.user["id"], "ADMIN", "announcement_archived", "announcement",
        f"Archived announcement '{row['title']}'.", ann_id, request.remote_addr,
    )
    db.commit()
    flash("Announcement archived.", "success")
    return redirect(url_for("admin.announcements"))


# ---------------------------------------------------------------------------
# 7. Mentor Analytics, Audit Log, Profile, Legacy Converter
# ---------------------------------------------------------------------------

@admin_bp.route("/analytics")
@admin_required
def analytics() -> Any:
    db = database.get_db()
    data = build_mentor_dashboard_data(db)
    return render_template("admin/analytics.html", data=data)


@admin_bp.route("/audit")
@admin_required
def audit_logs() -> Any:
    db = database.get_db()
    q = (request.args.get("q") or "").strip()
    role_filter = (request.args.get("role") or "").strip().upper()
    action_filter = (request.args.get("action") or "").strip()
    try:
        page = max(1, int(request.args.get("page") or "1"))
    except ValueError:
        page = 1
    per_page = 50

    clauses = []
    params: list[Any] = []
    if q:
        like = f"%{escape_like(q)}%"
        clauses.append("(al.summary LIKE ? ESCAPE '\\' OR al.action LIKE ? ESCAPE '\\' OR COALESCE(u.name,'') LIKE ? ESCAPE '\\')")
        params.extend([like, like, like])
    if role_filter in ("ADMIN", "STUDENT", "SYSTEM"):
        clauses.append("al.actor_role = ?")
        params.append(role_filter)
    if action_filter:
        clauses.append("al.action = ?")
        params.append(action_filter)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    total_count = int(
        db.execute(
            f"SELECT COUNT(*) FROM audit_logs al LEFT JOIN users u ON u.id = al.actor_id {where}",
            params,
        ).fetchone()[0]
    )
    total_pages = max(1, (total_count + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    rows = db.execute(
        f"""
        SELECT al.*, u.name AS actor_name
        FROM audit_logs al
        LEFT JOIN users u ON u.id = al.actor_id
        {where}
        ORDER BY al.created_at DESC, al.id DESC
        LIMIT ? OFFSET ?
        """,
        [*params, per_page, offset],
    ).fetchall()
    distinct_actions = [
        r[0] for r in db.execute("SELECT DISTINCT action FROM audit_logs ORDER BY action ASC").fetchall()
    ]
    return render_template(
        "admin/audit.html",
        logs=rows,
        total_count=total_count,
        page=page,
        total_pages=total_pages,
        distinct_actions=distinct_actions,
        filters={"q": q, "role": role_filter, "action": action_filter},
    )


@admin_bp.route("/audit/export-csv")
@admin_required
def export_audit_csv() -> Any:
    """Export audit trail as formula-safe CSV (records the export event itself)."""
    db = database.get_db()
    rows = db.execute(
        """
        SELECT al.id, al.created_at, u.name AS actor_name, al.actor_role,
               al.action, al.entity_type, al.entity_id, al.summary, al.ip_address
        FROM audit_logs al LEFT JOIN users u ON u.id = al.actor_id
        ORDER BY al.created_at DESC, al.id DESC
        LIMIT 2000
        """
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Timestamp", "Actor", "Role", "Action", "Entity Type", "Entity ID", "Summary", "IP Address"])
    for r in rows:
        writer.writerow([
            csv_safe_cell(r["id"]),
            csv_safe_cell(r["created_at"]),
            csv_safe_cell(r["actor_name"] or "System"),
            csv_safe_cell(r["actor_role"]),
            csv_safe_cell(r["action"]),
            csv_safe_cell(r["entity_type"]),
            csv_safe_cell(r["entity_id"] if r["entity_id"] is not None else ""),
            csv_safe_cell(r["summary"]),
            csv_safe_cell(r["ip_address"] or ""),
        ])
    log_audit(
        db, g.user["id"], "ADMIN", "audit_csv_exported", "audit_log",
        f"Exported audit log CSV ({len(rows)} row(s)).", None, request.remote_addr,
    )
    db.commit()
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit_log.csv"'},
    )


@admin_bp.route("/system")
@admin_required
def system_health() -> Any:
    """Enterprise operations console: DB integrity, WAL status, runtime metrics, and hot backups."""
    db_diag = database.verify_db_integrity(current_app.config["DATABASE_PATH"])
    backups = database.list_backups(current_app.config["BACKUP_FOLDER"])

    ext = current_app.extensions.get("sat_metrics", {})
    lock = ext.get("lock")
    raw_data = ext.get("data", {})
    if lock:
        with lock:
            m = dict(raw_data)
    else:
        m = dict(raw_data)
    total_req = int(m.get("total_requests", 0))
    avg_ms = round(float(m.get("total_duration_ms", 0.0)) / total_req, 1) if total_req > 0 else 0.0
    uptime_s = round(time.monotonic() - float(ext.get("started_at_monotonic", time.monotonic())), 1)

    metrics = {
        "total_requests": total_req,
        "status_2xx": int(m.get("status_2xx", 0)),
        "status_3xx": int(m.get("status_3xx", 0)),
        "status_4xx": int(m.get("status_4xx", 0)),
        "status_5xx": int(m.get("status_5xx", 0)),
        "slow_requests": int(m.get("slow_requests", 0)),
        "avg_latency_ms": avg_ms,
        "uptime_seconds": uptime_s,
        "started_at": ext.get("started_at_iso", "—"),
    }

    security_checks = [
        {"label": "Argon2id Password Hashing", "ok": ARGON2_AVAILABLE, "detail": "64 MiB memory-hard"},
        {"label": "Offline RFC Email Validator", "ok": EMAIL_VALIDATOR_AVAILABLE, "detail": "check_deliverability=False"},
        {"label": "SQLite WAL Concurrency", "ok": db_diag["journal_mode"] == "WAL", "detail": db_diag["journal_mode"]},
        {"label": "Foreign Keys Enforced", "ok": db_diag["foreign_keys"], "detail": "PRAGMA foreign_keys=ON"},
        {"label": "DB Integrity Check", "ok": db_diag["ok"], "detail": db_diag["integrity"]},
        {"label": "Global Rate Limiter", "ok": bool(current_app.config.get("RATE_LIMIT_ENABLED", True)), "detail": f"{current_app.config.get('GLOBAL_RATE_LIMIT_MAX', 240)} req/min"},
        {"label": "Session HttpOnly & SameSite", "ok": bool(current_app.config.get("SESSION_COOKIE_HTTPONLY", True)), "detail": f"SameSite={current_app.config.get('SESSION_COOKIE_SAMESITE', 'Lax')}"},
    ]

    return render_template(
        "admin/system.html",
        db_diag=db_diag,
        backups=backups,
        metrics=metrics,
        security_checks=security_checks,
        app_version=current_app.config.get("APP_VERSION", "2.1.0"),
        format_file_size=format_file_size,
    )


@admin_bp.route("/system/backup", methods=["POST"])
@admin_required
def create_backup() -> Any:
    """Trigger an atomic, integrity-verified SQLite hot backup snapshot."""
    label = (request.form.get("label") or "manual").strip()
    try:
        info = database.create_hot_backup(
            current_app.config["DATABASE_PATH"],
            current_app.config["BACKUP_FOLDER"],
            max_retained=int(current_app.config.get("MAX_BACKUPS_RETAINED", 20)),
            label=label,
        )
    except Exception as exc:
        flash(f"Backup failed: {exc}", "error")
        return redirect(url_for("admin.system_health"))

    db = database.get_db()
    log_audit(
        db, g.user["id"], "ADMIN", "db_backup_created", "system",
        f"Created verified SQLite backup '{info['filename']}' ({format_file_size(info['size_bytes'])}, sha256={info['sha256'][:12]}).",
        None, request.remote_addr,
    )
    db.commit()
    flash(f"Verified backup created: {info['filename']} (SHA-256: {info['sha256'][:12]}…).", "success")
    return redirect(url_for("admin.system_health"))


@admin_bp.route("/system/backups/<filename>/download")
@admin_required
def download_backup(filename: str) -> Any:
    """Download a verified SQLite backup snapshot (strict filename allowlist + path jail)."""
    if not _BACKUP_NAME_RE.match(filename):
        abort(400)
    path = _safe_folder_path("BACKUP_FOLDER", filename)
    if not path.is_file():
        abort(404)
    db = database.get_db()
    log_audit(
        db, g.user["id"], "ADMIN", "db_backup_downloaded", "system",
        f"Downloaded SQLite backup '{filename}'.", None, request.remote_addr,
    )
    db.commit()
    return send_file(path, as_attachment=True, download_name=filename, mimetype="application/x-sqlite3")


@admin_bp.route("/profile", methods=["GET", "POST"])
@admin_required
def profile() -> Any:
    db = database.get_db()
    if request.method == "POST":
        action = request.form.get("action") or "profile"
        if action == "password":
            current_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            confirm_pw = request.form.get("confirm_password") or ""
            row = db.execute("SELECT password_hash FROM users WHERE id = ?", (g.user["id"],)).fetchone()
            valid, _ = verify_password(row["password_hash"], current_pw)
            if not valid:
                flash("Current password is incorrect.", "error")
                return redirect(url_for("admin.profile"))
            ok, errs, _ = check_password_strength(new_pw)
            if not ok:
                for e in errs:
                    flash(e, "error")
                return redirect(url_for("admin.profile"))
            if new_pw != confirm_pw:
                flash("New passwords do not match.", "error")
                return redirect(url_for("admin.profile"))
            new_hash = hash_password(new_pw)
            db.execute(
                "UPDATE users SET password_hash = ?, session_version = session_version + 1, updated_at = ? WHERE id = ?",
                (new_hash, now_ist_iso(), g.user["id"]),
            )
            new_ver = int(db.execute("SELECT session_version FROM users WHERE id = ?", (g.user["id"],)).fetchone()["session_version"])
            session["session_version"] = new_ver
            log_audit(db, g.user["id"], "ADMIN", "password_changed", "user", "Administrator changed account password.", g.user["id"], request.remote_addr)
            db.commit()
            flash("Password updated securely with Argon2id.", "success")
            return redirect(url_for("admin.profile"))

        name = (request.form.get("name") or "").strip()
        dept = (request.form.get("department") or "").strip()
        if not name:
            flash("Display name is required.", "error")
        else:
            db.execute("UPDATE users SET name = ?, department = ?, updated_at = ? WHERE id = ?", (name[:100], dept[:80] or None, now_ist_iso(), g.user["id"]))
            db.commit()
            flash("Mentor profile updated.", "success")
        return redirect(url_for("admin.profile"))

    user = db.execute(
        "SELECT id, name, email, role, department, last_login_at, created_at FROM users WHERE id = ?",
        (g.user["id"],),
    ).fetchone()
    return render_template("admin/profile.html", profile=user)


@admin_bp.route("/extensions")
@admin_required
def extension_requests() -> Any:
    """Mentor queue for reviewing student deadline extension requests."""
    db = database.get_db()
    status_filter = (request.args.get("status") or "All").strip()
    clauses = []
    params: list[Any] = []
    if status_filter in ("Pending", "Approved", "Rejected"):
        clauses.append("er.status = ?")
        params.append(status_filter)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT er.*, u.name AS student_name, u.usn AS student_usn, u.email AS student_email,
               oa.title AS assignment_title, oa.deadline_date AS orig_deadline_date, oa.deadline_time AS orig_deadline_time,
               s.name AS subject_name, s.code AS subject_code
        FROM extension_requests er
        JOIN users u ON u.id = er.student_id
        JOIN official_assignments oa ON oa.id = er.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        {where}
        ORDER BY CASE er.status WHEN 'Pending' THEN 1 WHEN 'Approved' THEN 2 ELSE 3 END, er.created_at DESC
        """,
        params,
    ).fetchall()
    return render_template("admin/extensions.html", requests=rows, status_filter=status_filter)


@admin_bp.route("/extensions/<int:req_id>/decide", methods=["POST"])
@admin_required
def decide_extension(req_id: int) -> Any:
    db = database.get_db()
    req = db.execute(
        """
        SELECT er.*, oa.title AS assignment_title
        FROM extension_requests er JOIN official_assignments oa ON oa.id = er.assignment_id
        WHERE er.id = ?
        """,
        (req_id,),
    ).fetchone()
    if req is None:
        abort(404)
    decision = (request.form.get("decision") or "").strip()
    if decision not in ("Approved", "Rejected"):
        flash("Invalid decision.", "error")
        return redirect(url_for("admin.extension_requests"))
    mentor_note = (request.form.get("mentor_note") or "").strip()[:500]
    ts = now_ist_iso()

    granted_date: Optional[str] = None
    granted_time: Optional[str] = None
    if decision == "Approved":
        granted_date = (request.form.get("granted_date") or req["requested_date"]).strip()
        granted_time = (request.form.get("granted_time") or req["requested_time"] or "23:59").strip()[:5]
        try:
            date.fromisoformat(granted_date)
        except ValueError:
            flash("Granted deadline date must be YYYY-MM-DD.", "error")
            return redirect(url_for("admin.extension_requests"))
        # Apply per-student custom deadline (does NOT shift the whole class!)
        db.execute(
            """
            UPDATE assignment_recipients
            SET custom_deadline_date = ?, custom_deadline_time = ?, updated_at = ?
            WHERE assignment_id = ? AND student_id = ?
            """,
            (granted_date, granted_time, ts, req["assignment_id"], req["student_id"]),
        )
        notif_msg = f"Approved! Your personal deadline is now {granted_date} at {granted_time} IST."
        if mentor_note:
            notif_msg += f" Note: {mentor_note}"
    else:
        notif_msg = mentor_note or "Your deadline extension request was not approved."

    db.execute(
        """
        UPDATE extension_requests
        SET status = ?, granted_date = ?, granted_time = ?, mentor_note = ?,
            reviewed_by = ?, reviewed_at = ?
        WHERE id = ?
        """,
        (decision, granted_date, granted_time, mentor_note or None, g.user["id"], ts, req_id),
    )
    create_notification(
        db, int(req["student_id"]), "deadline_extended" if decision == "Approved" else "message",
        f"Extension {decision}: {req['assignment_title']}",
        notif_msg[:300],
        dedupe_key=f"ext_dec:{req_id}:{decision}:{ts}",
        link_url=f"/my-assignments/{req['assignment_id']}",
    )
    log_audit(
        db, g.user["id"], "ADMIN", f"extension_{decision.lower()}", "extension_request",
        f"{decision} extension request id={req_id} for assignment id={req['assignment_id']}.",
        req_id, request.remote_addr,
    )
    db.commit()
    flash(f"Extension request {decision.lower()}.", "success")
    return redirect(url_for("admin.extension_requests"))


@admin_bp.route("/messages")
@admin_required
def messages() -> Any:
    """Two-way Mentor academic messaging inbox & reply console."""
    db = database.get_db()
    admin_id = int(g.user["id"])
    inbox = db.execute(
        """
        SELECT dm.*, u.name AS sender_name, u.usn AS sender_usn, u.email AS sender_email
        FROM direct_messages dm JOIN users u ON u.id = dm.sender_id
        WHERE dm.recipient_id = ?
        ORDER BY dm.created_at DESC, dm.id DESC
        LIMIT 100
        """,
        (admin_id,),
    ).fetchall()
    sent = db.execute(
        """
        SELECT dm.*, u.name AS recipient_name, u.usn AS recipient_usn
        FROM direct_messages dm JOIN users u ON u.id = dm.recipient_id
        WHERE dm.sender_id = ?
        ORDER BY dm.created_at DESC, dm.id DESC
        LIMIT 100
        """,
        (admin_id,),
    ).fetchall()
    students_list = db.execute(
        "SELECT id, name, usn FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name)"
    ).fetchall()
    db.execute("UPDATE direct_messages SET is_read = 1 WHERE recipient_id = ? AND is_read = 0", (admin_id,))
    db.commit()
    return render_template("admin/messages.html", inbox=inbox, sent=sent, students_list=students_list)


@admin_bp.route("/messages/reply", methods=["POST"])
@admin_required
def reply_message() -> Any:
    db = database.get_db()
    raw_sid = (request.form.get("recipient_id") or "").strip()
    subject = (request.form.get("subject") or "").strip()[:160]
    body = (request.form.get("body") or "").strip()[:2000]
    if not raw_sid.isdigit() or not subject or not body:
        flash("Recipient, subject, and message body are required.", "error")
        return redirect(url_for("admin.messages"))
    stu = db.execute("SELECT id, name FROM users WHERE id = ? AND role = 'STUDENT'", (int(raw_sid),)).fetchone()
    if stu is None:
        flash("Selected student not found.", "error")
        return redirect(url_for("admin.messages"))
    cur = db.execute(
        "INSERT INTO direct_messages (sender_id, recipient_id, subject, body, created_at) VALUES (?, ?, ?, ?, ?)",
        (g.user["id"], stu["id"], subject, body, now_ist_iso()),
    )
    create_notification(
        db, int(stu["id"]), "message",
        f"Message from Mentor: {subject[:80]}",
        body[:180],
        dedupe_key=f"msg:{cur.lastrowid}:{stu['id']}",
        link_url="/announcements",
    )
    log_audit(
        db, g.user["id"], "ADMIN", "mentor_message_sent", "message",
        f"Sent academic message to student id={stu['id']}.", int(cur.lastrowid), request.remote_addr,
    )
    db.commit()
    flash("Reply sent to student.", "success")
    return redirect(url_for("admin.messages"))


@admin_bp.route("/gradebook")
@admin_required
def gradebook() -> Any:
    """Enterprise Spreadsheet-style Gradebook Matrix with GPA & letter grades."""
    db = database.get_db()
    subj_raw = (request.args.get("subject_id") or "").strip()
    dept = (request.args.get("department") or "").strip()
    sem_raw = (request.args.get("semester") or "").strip()
    section = (request.args.get("section") or "").strip()

    subject_id = int(subj_raw) if subj_raw.isdigit() else None
    semester = int(sem_raw) if sem_raw.isdigit() else None
    data = build_gradebook_matrix(db, subject_id=subject_id, department=dept, semester=semester, section=section)

    subjects_list = db.execute("SELECT id, name, code FROM academic_subjects WHERE status = 'Active' ORDER BY LOWER(name)").fetchall()
    departments = [r[0] for r in db.execute("SELECT DISTINCT department FROM users WHERE role = 'STUDENT' AND department IS NOT NULL AND TRIM(department) != '' ORDER BY department").fetchall()]
    sections = [r[0] for r in db.execute("SELECT DISTINCT section FROM users WHERE role = 'STUDENT' AND section IS NOT NULL AND TRIM(section) != '' ORDER BY section").fetchall()]
    return render_template(
        "admin/gradebook.html",
        gb=data,
        subjects=subjects_list,
        departments=departments,
        sections=sections,
        filters={"subject_id": subj_raw, "department": dept, "semester": sem_raw, "section": section},
    )


@admin_bp.route("/gradebook/export-csv")
@admin_required
def export_gradebook_csv() -> Any:
    """Formula-safe CSV export of the institutional Gradebook Matrix (audit logged)."""
    db = database.get_db()
    subj_raw = (request.args.get("subject_id") or "").strip()
    subject_id = int(subj_raw) if subj_raw.isdigit() else None
    data = build_gradebook_matrix(db, subject_id=subject_id)

    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["Student Name", "USN", "Email"] + [f"{a['subject_code']}: {a['title']} (/{a['max_marks']})" for a in data["assignments"]] + ["Obtained", "Possible", "Percentage", "Grade", "Grade Point"]
    writer.writerow(header)
    for row in data["rows"]:
        st = row["student"]
        writer.writerow(
            [csv_safe_cell(st["name"]), csv_safe_cell(st["usn"] or ""), csv_safe_cell(st["email"])]
            + [csv_safe_cell(c["display"]) for c in row["cells"]]
            + [
                csv_safe_cell(row["marks_obtained"]),
                csv_safe_cell(row["marks_possible"]),
                csv_safe_cell(row["pct"] if row["pct"] is not None else ""),
                csv_safe_cell(row["letter_grade"]),
                csv_safe_cell(row["grade_point"] if row["pct"] is not None else ""),
            ]
        )
    log_audit(
        db, g.user["id"], "ADMIN", "gradebook_csv_exported", "gradebook",
        f"Exported gradebook CSV ({len(data['rows'])} student row(s)).", subject_id, request.remote_addr,
    )
    db.commit()
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="gradebook_matrix.csv"'},
    )


@admin_bp.route("/assignments/<int:assignment_id>/similarity")
@admin_required
def assignment_similarity(assignment_id: int) -> Any:
    """Offline academic integrity & submission similarity report (SHA-256 + shingle Jaccard)."""
    db = database.get_db()
    asg = db.execute(
        "SELECT oa.*, s.name AS subject_name, s.code AS subject_code FROM official_assignments oa JOIN academic_subjects s ON s.id = oa.subject_id WHERE oa.id = ?",
        (assignment_id,),
    ).fetchone()
    if asg is None:
        abort(404)
    report = build_similarity_report(db, assignment_id, current_app.config["SUBMISSIONS_FOLDER"])
    log_audit(
        db, g.user["id"], "ADMIN", "similarity_report_viewed", "official_assignment",
        f"Generated offline similarity report for assignment id={assignment_id} ({report['total_checked']} submissions).",
        assignment_id, request.remote_addr,
    )
    db.commit()
    return render_template("admin/similarity.html", assignment=asg, report=report)


@admin_bp.route("/settings", methods=["GET", "POST"])
@admin_required
def settings() -> Any:
    """Institutional branding, grading scale & site-wide notice banner console."""
    db = database.get_db()
    if request.method == "POST":
        updates = {
            "institution_name": request.form.get("institution_name", ""),
            "department_name": request.form.get("department_name", ""),
            "academic_year": request.form.get("academic_year", ""),
            "pass_percentage": request.form.get("pass_percentage", "40"),
            "late_grace_minutes": request.form.get("late_grace_minutes", "0"),
            "notice_banner": request.form.get("notice_banner", ""),
        }
        update_system_settings(db, updates, int(g.user["id"]))
        log_audit(
            db, g.user["id"], "ADMIN", "system_settings_updated", "system",
            "Updated institutional branding/policy settings.", None, request.remote_addr,
        )
        db.commit()
        flash("Institutional settings saved.", "success")
        return redirect(url_for("admin.settings"))

    current = get_system_settings(db)
    return render_template("admin/settings.html", settings=current)


@admin_bp.route("/legacy")
@admin_required
def legacy_records() -> Any:
    """View legacy V1.0 personal subjects/assignments privately (never auto-published)."""
    db = database.get_db()
    subjects = db.execute("SELECT * FROM subjects WHERE user_id = ? ORDER BY LOWER(subject_name)", (g.user["id"],)).fetchall()
    assignments = db.execute(
        """
        SELECT a.*, s.subject_name, s.subject_code
        FROM assignments a JOIN subjects s ON s.id = a.subject_id
        WHERE a.user_id = ? ORDER BY a.due_date DESC
        """,
        (g.user["id"],),
    ).fetchall()
    official_subjects = db.execute("SELECT id, name, code FROM academic_subjects WHERE status = 'Active' ORDER BY LOWER(name)").fetchall()
    return render_template("admin/legacy.html", subjects=subjects, assignments=assignments, official_subjects=official_subjects)


@admin_bp.route("/legacy/convert-subject/<int:subject_id>", methods=["POST"])
@admin_required
def convert_legacy_subject(subject_id: int) -> Any:
    db = database.get_db()
    subj = db.execute("SELECT * FROM subjects WHERE id = ? AND user_id = ?", (subject_id, g.user["id"])).fetchone()
    if subj is None:
        abort(404)
    code = (subj["subject_code"] or subj["subject_name"][:8]).strip().upper()
    try:
        db.execute(
            "INSERT INTO academic_subjects (name, code, status, created_by, created_at, updated_at) VALUES (?, ?, 'Active', ?, ?, ?)",
            (subj["subject_name"], code[:30], g.user["id"], now_ist_iso(), now_ist_iso()),
        )
        db.commit()
        flash(f"Converted '{subj['subject_name']}' into an official institutional subject.", "success")
    except sqlite3.IntegrityError:
        flash(f"An official subject with code '{code}' already exists.", "error")
    return redirect(url_for("admin.legacy_records"))


@admin_bp.route("/legacy/convert-assignment/<int:assignment_id>", methods=["POST"])
@admin_required
def convert_legacy_assignment(assignment_id: int) -> Any:
    db = database.get_db()
    a = db.execute("SELECT * FROM assignments WHERE id = ? AND user_id = ?", (assignment_id, g.user["id"])).fetchone()
    if a is None:
        abort(404)
    try:
        target_sid = int(request.form.get("target_subject_id") or "0")
    except ValueError:
        flash("Select a target official subject.", "error")
        return redirect(url_for("admin.legacy_records"))
    if db.execute("SELECT 1 FROM academic_subjects WHERE id = ?", (target_sid,)).fetchone() is None:
        flash("Selected official subject does not exist.", "error")
        return redirect(url_for("admin.legacy_records"))
    ts = now_ist_iso()
    cur = db.execute(
        """
        INSERT INTO official_assignments
            (subject_id, created_by, title, description, priority, assigned_date, deadline_date,
             deadline_time, max_marks, estimated_minutes, status, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, '23:59', 100, ?, 'Draft', ?, ?)
        """,
        (target_sid, g.user["id"], a["title"], a["description"], a["priority"], today_ist().isoformat(), a["due_date"], a["estimated_minutes"], ts, ts),
    )
    db.commit()
    flash("Copied legacy task as an official DRAFT assignment. Review before publishing!", "success")
    return redirect(url_for("admin.edit_assignment", assignment_id=cur.lastrowid))
