"""STUDENT V2.0 blueprint: Official enrolled subjects, teacher assignments,
versioned document submissions, announcements, direct messages, profile,
global search, and official analytics.

Every endpoint independently enforces @student_required or strict ownership.
"""

from __future__ import annotations

import mimetypes
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from datetime import date

import database
from authz import login_required, student_required
from security import (
    check_password_strength,
    compute_sha256,
    escape_like,
    hash_password,
    sanitize_download_filename,
    validate_document_upload,
    validate_registration_email,
    verify_password,
)
from services import format_file_size, safe_original_filename
from time_utils import format_ist_display, is_past_deadline, now_ist, now_ist_iso, time_remaining_label
from v2_services import (
    build_ics_calendar,
    build_student_official_analytics,
    create_notification,
    get_latest_submission_map,
    log_audit,
)
from v3_services import build_student_transcript

student_v2_bp = Blueprint("student_v2", __name__)


def _safe_folder_path(folder_key: str, stored_name: str) -> Path:
    base = Path(current_app.config[folder_key]).resolve()
    base.mkdir(parents=True, exist_ok=True)
    safe = Path(stored_name).name
    target = (base / safe).resolve()
    if not target.is_relative_to(base) or target == base:
        abort(400)
    return target


# ---------------------------------------------------------------------------
# 1. Enrolled Institutional Subjects (Read-Only for Students)
# ---------------------------------------------------------------------------

@student_v2_bp.route("/my-subjects")
@student_required
def my_subjects() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    rows = db.execute(
        """
        SELECT s.*, se.enrolled_at,
               (SELECT COUNT(*) FROM official_assignments oa
                JOIN assignment_recipients ar ON ar.assignment_id = oa.id AND ar.student_id = ?
                WHERE oa.subject_id = s.id AND oa.status = 'Published') AS assignment_count,
               (SELECT COUNT(DISTINCT sub.assignment_id) FROM submissions sub
                JOIN official_assignments oa ON oa.id = sub.assignment_id
                WHERE sub.student_id = ? AND oa.subject_id = s.id AND oa.status = 'Published'
                  AND sub.evaluation_status != 'Returned for Revision') AS submitted_count
        FROM subject_enrollments se
        JOIN academic_subjects s ON s.id = se.subject_id
        WHERE se.student_id = ? AND se.status = 'Active' AND s.status = 'Active'
        ORDER BY LOWER(s.name) ASC
        """,
        (uid, uid, uid),
    ).fetchall()
    return render_template("student/my_subjects.html", subjects=rows)


# ---------------------------------------------------------------------------
# 2. Official Assignments (Read + Progress + Versioned Document Submission)
# ---------------------------------------------------------------------------

@student_v2_bp.route("/my-assignments")
@student_required
def my_assignments() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    q = (request.args.get("q") or "").strip().lower()
    status_filter = (request.args.get("status") or "").strip()
    subject_filter = (request.args.get("subject_id") or "").strip()
    sort = (request.args.get("sort") or "deadline").strip()

    rows = db.execute(
        """
        SELECT ar.progress_status, ar.assigned_at, ar.custom_deadline_date, ar.custom_deadline_time,
               oa.*, s.name AS subject_name, s.code AS subject_code, s.color AS subject_color
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.student_id = ? AND oa.status = 'Published'
        ORDER BY COALESCE(ar.custom_deadline_date, oa.deadline_date) ASC,
                 COALESCE(ar.custom_deadline_time, oa.deadline_time) ASC
        """,
        (uid,),
    ).fetchall()

    latest_map = get_latest_submission_map(db, student_id=uid)
    ref_now = now_ist()
    items = []
    for r in rows:
        aid = int(r["id"])
        if subject_filter.isdigit() and int(r["subject_id"]) != int(subject_filter):
            continue
        if q and q not in (r["title"] + " " + r["subject_name"] + " " + (r["subject_code"] or "")).lower():
            continue
        eff_date = r["custom_deadline_date"] or r["deadline_date"]
        eff_time = r["custom_deadline_time"] or r["deadline_time"]
        sub = latest_map.get((aid, uid))
        past_dl = is_past_deadline(eff_date, eff_time, reference=ref_now)
        is_overdue = past_dl and (sub is None or sub["evaluation_status"] == "Returned for Revision")
        display_status = sub["evaluation_status"] if sub is not None else r["progress_status"]
        if status_filter == "overdue" and not is_overdue:
            continue
        elif status_filter == "pending" and sub is not None and sub["evaluation_status"] != "Returned for Revision":
            continue
        elif status_filter == "submitted" and (sub is None or sub["evaluation_status"] == "Returned for Revision"):
            continue
        elif status_filter == "evaluated" and (sub is None or sub["evaluation_status"] != "Evaluated"):
            continue
        elif status_filter == "in_progress" and r["progress_status"] != "In Progress":
            continue
        items.append(
            {
                **dict(r),
                "deadline_date": eff_date,
                "deadline_time": eff_time,
                "has_extension": bool(r["custom_deadline_date"]),
                "submission": sub,
                "is_overdue": is_overdue,
                "display_status": display_status,
                "countdown": time_remaining_label(eff_date, eff_time),
            }
        )

    if sort == "newest":
        items.sort(key=lambda x: (x["published_at"] or x["created_at"]), reverse=True)
    elif sort == "priority":
        pr_rank = {"High": 0, "Medium": 1, "Low": 2}
        items.sort(key=lambda x: (pr_rank.get(x["priority"], 2), x["deadline_date"]))

    enrolled_subjects = db.execute(
        """
        SELECT s.id, s.name, s.code
        FROM subject_enrollments se JOIN academic_subjects s ON s.id = se.subject_id
        WHERE se.student_id = ? AND se.status = 'Active' AND s.status = 'Active'
        ORDER BY LOWER(s.name)
        """,
        (uid,),
    ).fetchall()

    return render_template(
        "student/my_assignments.html",
        items=items,
        subjects=enrolled_subjects,
        filters={"q": q, "status": status_filter, "subject_id": subject_filter, "sort": sort},
    )


@student_v2_bp.route("/my-assignments/board")
@student_required
def assignment_board() -> Any:
    """Interactive Official Coursework Kanban Board grouped by real workflow state."""
    db = database.get_db()
    uid = int(g.user["id"])
    rows = db.execute(
        """
        SELECT ar.progress_status, ar.custom_deadline_date, ar.custom_deadline_time,
               oa.id, oa.title, oa.priority, oa.max_marks, oa.deadline_date, oa.deadline_time,
               s.name AS subject_name, s.code AS subject_code, s.color AS subject_color
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.student_id = ? AND oa.status = 'Published'
        ORDER BY COALESCE(ar.custom_deadline_date, oa.deadline_date) ASC
        """,
        (uid,),
    ).fetchall()
    latest_map = get_latest_submission_map(db, student_id=uid)
    ref_now = now_ist()
    columns: dict[str, list[dict[str, Any]]] = {
        "Assigned": [],
        "In Progress": [],
        "Submitted / Review": [],
        "Evaluated / Revision": [],
    }
    for r in rows:
        sub = latest_map.get((int(r["id"]), uid))
        eff_d = r["custom_deadline_date"] or r["deadline_date"]
        eff_t = r["custom_deadline_time"] or r["deadline_time"]
        is_overdue = is_past_deadline(eff_d, eff_t, reference=ref_now) and (sub is None or sub["evaluation_status"] == "Returned for Revision")
        card = {
            **dict(r),
            "effective_date": eff_d,
            "effective_time": eff_t,
            "has_extension": bool(r["custom_deadline_date"]),
            "submission": sub,
            "is_overdue": is_overdue,
            "countdown": time_remaining_label(eff_d, eff_t),
        }
        if sub is None:
            if r["progress_status"] == "In Progress":
                columns["In Progress"].append(card)
            else:
                columns["Assigned"].append(card)
        elif sub["evaluation_status"] in ("Evaluated", "Returned for Revision"):
            columns["Evaluated / Revision"].append(card)
        else:
            columns["Submitted / Review"].append(card)
    return render_template("student/assignment_board.html", columns=columns)


@student_v2_bp.route("/my-transcript")
@student_required
def my_transcript() -> Any:
    """Printable Official Academic Transcript with CGPA, letter grades & earned badges."""
    db = database.get_db()
    transcript = build_student_transcript(db, int(g.user["id"]))
    return render_template("student/transcript.html", tr=transcript)


@student_v2_bp.route("/my-assignments/<int:assignment_id>")
@student_required
def my_assignment_detail(assignment_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        """
        SELECT ar.progress_status, ar.assigned_at, ar.custom_deadline_date, ar.custom_deadline_time,
               oa.*, s.name AS subject_name, s.code AS subject_code, s.color AS subject_color
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.assignment_id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if row is None:
        abort(403)

    eff_date = row["custom_deadline_date"] or row["deadline_date"]
    eff_time = row["custom_deadline_time"] or row["deadline_time"]

    submissions = db.execute(
        """
        SELECT * FROM submissions
        WHERE assignment_id = ? AND student_id = ?
        ORDER BY version_number DESC
        """,
        (assignment_id, uid),
    ).fetchall()

    latest = submissions[0] if submissions else None
    past_dl = is_past_deadline(eff_date, eff_time, reference=now_ist())
    can_upload = True
    upload_block_reason = ""
    if past_dl and not row["allow_late"]:
        can_upload = False
        upload_block_reason = "Deadline has passed and late submissions are not permitted for this assignment."
    elif latest is not None and not row["allow_resubmission"] and latest["evaluation_status"] != "Returned for Revision":
        can_upload = False
        upload_block_reason = "Resubmission is disabled for this assignment."

    rubrics = db.execute(
        "SELECT * FROM assignment_rubrics WHERE assignment_id = ? ORDER BY sort_order ASC, id ASC",
        (assignment_id,),
    ).fetchall()
    rubric_scores = {}
    if latest is not None and rubrics:
        for sr in db.execute(
            "SELECT * FROM submission_rubric_scores WHERE submission_id = ?",
            (latest["id"],),
        ).fetchall():
            rubric_scores[int(sr["rubric_id"])] = sr

    # Strict Q&A isolation: class comments + ONLY this student's private thread
    comments = db.execute(
        """
        SELECT c.*, u.name AS author_name
        FROM assignment_comments c JOIN users u ON u.id = c.author_id
        WHERE c.assignment_id = ?
          AND (c.is_private = 0 OR c.private_student_id = ?)
        ORDER BY c.is_pinned DESC, c.created_at ASC, c.id ASC
        """,
        (assignment_id, uid),
    ).fetchall()

    ext_requests = db.execute(
        """
        SELECT * FROM extension_requests
        WHERE assignment_id = ? AND student_id = ?
        ORDER BY created_at DESC, id DESC
        """,
        (assignment_id, uid),
    ).fetchall()

    return render_template(
        "student/assignment_detail.html",
        assignment=row,
        effective_deadline_date=eff_date,
        effective_deadline_time=eff_time,
        has_extension=bool(row["custom_deadline_date"]),
        submissions=submissions,
        latest=latest,
        rubrics=rubrics,
        rubric_scores=rubric_scores,
        comments=comments,
        ext_requests=ext_requests,
        is_overdue=past_dl and (latest is None or latest["evaluation_status"] == "Returned for Revision"),
        past_dl=past_dl,
        can_upload=can_upload,
        upload_block_reason=upload_block_reason,
        countdown=time_remaining_label(eff_date, eff_time),
        format_file_size=format_file_size,
        format_ist_display=format_ist_display,
        max_upload_mb=current_app.config["MAX_UPLOAD_MB"],
    )


@student_v2_bp.route("/my-assignments/<int:assignment_id>/comments", methods=["POST"])
@student_required
def post_comment(assignment_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    rec = db.execute(
        """
        SELECT oa.id, oa.title
        FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id
        WHERE ar.assignment_id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if rec is None:
        abort(403)
    body = (request.form.get("body") or "").strip()[:2000]
    if not body:
        flash("Question or comment cannot be empty.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))
    is_private = 1 if request.form.get("is_private") == "1" else 0
    priv_sid = uid if is_private else None
    cur = db.execute(
        """
        INSERT INTO assignment_comments
            (assignment_id, author_id, author_role, body, is_private, private_student_id, is_pinned, created_at)
        VALUES (?, ?, 'STUDENT', ?, ?, ?, 0, ?)
        """,
        (assignment_id, uid, body, is_private, priv_sid, now_ist_iso()),
    )
    admin_row = db.execute("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
    if admin_row is not None:
        create_notification(
            db, int(admin_row["id"]), "message",
            f"Question on {rec['title']}",
            f"{g.user['name']}" + (" [Private]" if is_private else "") + f": {body[:140]}",
            dedupe_key=f"stu_qa:{cur.lastrowid}:admin",
            link_url=f"/admin/assignments/{assignment_id}",
        )
    log_audit(
        db, uid, "STUDENT", "assignment_comment_posted", "official_assignment",
        f"Student id={uid} posted {'private' if is_private else 'class'} question on assignment id={assignment_id}.",
        int(cur.lastrowid), request.remote_addr,
    )
    db.commit()
    flash("Question posted.", "success")
    return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))


@student_v2_bp.route("/my-assignments/<int:assignment_id>/request-extension", methods=["POST"])
@student_required
def request_extension(assignment_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    rec = db.execute(
        """
        SELECT oa.id, oa.title
        FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id
        WHERE ar.assignment_id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if rec is None:
        abort(403)
    pending_exists = db.execute(
        "SELECT 1 FROM extension_requests WHERE assignment_id = ? AND student_id = ? AND status = 'Pending'",
        (assignment_id, uid),
    ).fetchone()
    if pending_exists is not None:
        flash("You already have a pending extension request for this assignment.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))
    req_date = (request.form.get("requested_date") or "").strip()
    req_time = (request.form.get("requested_time") or "23:59").strip()[:5]
    reason = (request.form.get("reason") or "").strip()[:1000]
    try:
        date.fromisoformat(req_date)
    except ValueError:
        flash("Enter a valid requested deadline date (YYYY-MM-DD).", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))
    if len(reason) < 8:
        flash("Please provide a brief justification (at least 8 characters).", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))

    cur = db.execute(
        """
        INSERT INTO extension_requests
            (assignment_id, student_id, requested_date, requested_time, reason, status, created_at)
        VALUES (?, ?, ?, ?, ?, 'Pending', ?)
        """,
        (assignment_id, uid, req_date, req_time, reason, now_ist_iso()),
    )
    admin_row = db.execute("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
    if admin_row is not None:
        create_notification(
            db, int(admin_row["id"]), "message",
            f"Extension Request: {rec['title']}",
            f"{g.user['name']} requested until {req_date} {req_time} IST.",
            dedupe_key=f"ext_req:{cur.lastrowid}:admin",
            link_url="/admin/extensions",
        )
    log_audit(
        db, uid, "STUDENT", "extension_requested", "extension_request",
        f"Student id={uid} requested deadline extension for assignment id={assignment_id}.",
        int(cur.lastrowid), request.remote_addr,
    )
    db.commit()
    flash("Extension request submitted to your mentor.", "success")
    return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))


@student_v2_bp.route("/my-assignments/<int:assignment_id>/progress", methods=["POST"])
@student_required
def update_progress(assignment_id: int) -> Any:
    """Students may ONLY mark unsubmitted work as Assigned or In Progress (never Completed/Evaluated!)."""
    db = database.get_db()
    uid = int(g.user["id"])
    rec = db.execute(
        "SELECT progress_status FROM assignment_recipients WHERE assignment_id = ? AND student_id = ?",
        (assignment_id, uid),
    ).fetchone()
    if rec is None:
        abort(403)
    new_status = (request.form.get("progress_status") or "").strip()
    if new_status not in ("Assigned", "In Progress"):
        flash("Students can only mark unsubmitted official work as Assigned or In Progress. Upload a document to submit.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))
    if rec["progress_status"] not in ("Assigned", "In Progress"):
        flash("Cannot revert status after submission.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))
    db.execute(
        "UPDATE assignment_recipients SET progress_status = ?, updated_at = ? WHERE assignment_id = ? AND student_id = ?",
        (new_status, now_ist_iso(), assignment_id, uid),
    )
    db.commit()
    flash(f"Progress updated to {new_status}.", "success")
    return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))


@student_v2_bp.route("/my-assignments/<int:assignment_id>/material")
@student_required
def download_material(assignment_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        """
        SELECT oa.attachment_original_name, oa.attachment_stored_name, oa.attachment_content_type
        FROM official_assignments oa
        JOIN assignment_recipients ar ON ar.assignment_id = oa.id
        WHERE oa.id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if row is None or not row["attachment_stored_name"]:
        abort(403)
    path = _safe_folder_path("MATERIALS_FOLDER", row["attachment_stored_name"])
    if not path.is_file():
        abort(404)
    return send_file(
        path,
        as_attachment=True,
        download_name=sanitize_download_filename(row["attachment_original_name"], "material"),
        mimetype=row["attachment_content_type"] or "application/octet-stream",
    )


@student_v2_bp.route("/my-assignments/calendar.ics")
@student_required
def export_calendar_ics() -> Any:
    """Export all published official assignment deadlines as an RFC 5545 .ics calendar."""
    db = database.get_db()
    uid = int(g.user["id"])
    rows = db.execute(
        """
        SELECT oa.id, oa.title, oa.description, oa.deadline_date, oa.deadline_time,
               s.name AS subject_name, s.code AS subject_code
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.student_id = ? AND oa.status = 'Published'
        ORDER BY oa.deadline_date ASC, oa.deadline_time ASC
        """,
        (uid,),
    ).fetchall()
    events = [
        {
            "uid": f"official-{r['id']}-u{uid}",
            "title": f"[{r['subject_code']}] {r['title']}",
            "description": f"Subject: {r['subject_name']} ({r['subject_code']})\n{r['description'] or ''}".strip(),
            "deadline_date": r["deadline_date"],
            "deadline_time": r["deadline_time"],
            "category": r["subject_name"],
        }
        for r in rows
    ]
    payload = build_ics_calendar(events, calendar_name="Official Assignment Deadlines")
    return Response(
        payload,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="official_deadlines.ics"'},
    )


@student_v2_bp.route("/my-assignments/<int:assignment_id>/calendar.ics")
@student_required
def export_single_assignment_ics(assignment_id: int) -> Any:
    """Export a single published official assignment deadline as an .ics file."""
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        """
        SELECT oa.id, oa.title, oa.description, oa.deadline_date, oa.deadline_time,
               s.name AS subject_name, s.code AS subject_code
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE oa.id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if row is None:
        abort(403)
    payload = build_ics_calendar(
        [
            {
                "uid": f"official-{row['id']}-u{uid}",
                "title": f"[{row['subject_code']}] {row['title']}",
                "description": f"Subject: {row['subject_name']} ({row['subject_code']})\n{row['description'] or ''}".strip(),
                "deadline_date": row["deadline_date"],
                "deadline_time": row["deadline_time"],
                "category": row["subject_name"],
            }
        ],
        calendar_name=f"{row['subject_code']} Deadline",
    )
    return Response(
        payload,
        mimetype="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="assignment_{assignment_id}.ics"'},
    )


@student_v2_bp.route("/my-assignments/<int:assignment_id>/submit", methods=["POST"])
@student_required
def submit_document(assignment_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        """
        SELECT oa.*, ar.progress_status,
               COALESCE(ar.custom_deadline_date, oa.deadline_date) AS effective_deadline_date,
               COALESCE(ar.custom_deadline_time, oa.deadline_time) AS effective_deadline_time
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        WHERE ar.assignment_id = ? AND ar.student_id = ? AND oa.status = 'Published'
        """,
        (assignment_id, uid),
    ).fetchone()
    if row is None:
        abort(403)

    # Server-side timestamp strictly (NEVER trust client date/time!)
    server_now = now_ist()
    submitted_at_iso = server_now.strftime("%Y-%m-%d %H:%M:%S")
    is_late = 1 if is_past_deadline(row["effective_deadline_date"], row["effective_deadline_time"], reference=server_now) else 0

    if is_late and not row["allow_late"]:
        flash("Late submissions are not allowed for this assignment.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))

    existing_latest = db.execute(
        "SELECT * FROM submissions WHERE assignment_id = ? AND student_id = ? ORDER BY version_number DESC LIMIT 1",
        (assignment_id, uid),
    ).fetchone()
    if existing_latest is not None and not row["allow_resubmission"] and existing_latest["evaluation_status"] != "Returned for Revision":
        flash("Resubmission is not permitted for this assignment.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))

    file_obj = request.files.get("document")
    if file_obj is None or not file_obj.filename:
        flash("Please choose a document file to upload.", "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))

    raw_bytes = file_obj.read()
    ok, ext, err = validate_document_upload(
        file_obj.filename,
        raw_bytes,
        current_app.config["ALLOWED_SUBMISSION_EXTENSIONS"],
        current_app.config["MAX_CONTENT_LENGTH"],
    )
    if not ok:
        flash(err, "error")
        return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))

    orig_name = safe_original_filename(file_obj.filename)
    stored_name = f"sub_{assignment_id}_{uid}_{uuid.uuid4().hex}.{ext}"
    target = _safe_folder_path("SUBMISSIONS_FOLDER", stored_name)
    remarks = (request.form.get("student_remarks") or "").strip()[:1000]
    digest = compute_sha256(raw_bytes)
    ctype = mimetypes.guess_type(orig_name)[0] or "application/octet-stream"

    # Write file first, then atomically allocate version_number with retry on concurrent upload
    target.write_bytes(raw_bytes)
    sub_id: Optional[int] = None
    next_version = 1
    try:
        for attempt in range(5):
            try:
                cur_max_row = db.execute(
                    "SELECT COALESCE(MAX(version_number), 0) AS max_v FROM submissions WHERE assignment_id = ? AND student_id = ?",
                    (assignment_id, uid),
                ).fetchone()
                next_version = int(cur_max_row["max_v"]) + 1
                cur = db.execute(
                    """
                    INSERT INTO submissions (
                        assignment_id, student_id, version_number, original_filename, stored_filename,
                        file_size, file_type, content_type, sha256_hash, student_remarks,
                        submitted_at, is_late, evaluation_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Submitted')
                    """,
                    (
                        assignment_id, uid, next_version, orig_name, stored_name,
                        len(raw_bytes), ext.upper(), ctype, digest, remarks or None,
                        submitted_at_iso, is_late,
                    ),
                )
                sub_id = int(cur.lastrowid)
                break
            except sqlite3.IntegrityError:
                db.rollback()
                if attempt == 4:
                    raise
        if sub_id is None:
            raise RuntimeError("Failed to record submission version.")

        new_prog = "Resubmitted" if next_version > 1 else "Submitted"
        db.execute(
            "UPDATE assignment_recipients SET progress_status = ?, updated_at = ? WHERE assignment_id = ? AND student_id = ?",
            (new_prog, submitted_at_iso, assignment_id, uid),
        )

        # Notify mentor (sole ADMIN)
        admin_row = db.execute("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
        if admin_row is not None:
            create_notification(
                db,
                int(admin_row["id"]),
                "submission",
                f"{'Resubmitted' if next_version > 1 else 'New Submission'}: {row['title']}",
                f"{g.user['name']} uploaded v{next_version} ({orig_name})" + (" [LATE]" if is_late else ""),
                dedupe_key=f"sub:{sub_id}:admin",
                link_url=f"/admin/assignments/{assignment_id}",
            )

        log_audit(
            db, uid, "STUDENT", "assignment_submitted", "submission",
            f"Student id={uid} submitted v{next_version} for assignment id={assignment_id} ({'LATE' if is_late else 'on time'}).",
            sub_id, request.remote_addr,
        )
        db.commit()
    except Exception:
        db.rollback()
        try:
            if target.is_file():
                target.unlink()
        except OSError:
            pass
        raise

    flash(
        f"Submission v{next_version} received on {format_ist_display(submitted_at_iso)}"
        + (" (marked Submitted Late)." if is_late else "."),
        "success",
    )
    return redirect(url_for("student_v2.my_assignment_detail", assignment_id=assignment_id))


@student_v2_bp.route("/submissions/<int:submission_id>/receipt")
@student_required
def submission_receipt(submission_id: int) -> Any:
    """Official printable submission verification receipt (strictly owner-scoped)."""
    db = database.get_db()
    uid = int(g.user["id"])
    row = db.execute(
        """
        SELECT sub.*, u.name AS student_name, u.usn AS student_usn, u.email AS student_email,
               u.department AS student_department, u.semester AS student_semester, u.section AS student_section,
               oa.title AS assignment_title, oa.max_marks, oa.deadline_date, oa.deadline_time,
               s.name AS subject_name, s.code AS subject_code
        FROM submissions sub
        JOIN users u ON u.id = sub.student_id
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE sub.id = ? AND sub.student_id = ?
        """,
        (submission_id, uid),
    ).fetchone()
    if row is None:
        abort(403)
    rubric_breakdown = db.execute(
        """
        SELECT r.criterion_name, r.max_points, s.score, s.comment
        FROM assignment_rubrics r
        LEFT JOIN submission_rubric_scores s ON s.rubric_id = r.id AND s.submission_id = ?
        WHERE r.assignment_id = ?
        ORDER BY r.sort_order ASC, r.id ASC
        """,
        (submission_id, row["assignment_id"]),
    ).fetchall()
    return render_template(
        "student/submission_receipt.html",
        receipt=row,
        rubric_breakdown=rubric_breakdown,
        format_file_size=format_file_size,
        format_ist_display=format_ist_display,
    )


@student_v2_bp.route("/submissions/<int:submission_id>/download")
@student_required
def download_own_submission(submission_id: int) -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    sub = db.execute(
        "SELECT * FROM submissions WHERE id = ? AND student_id = ?",
        (submission_id, uid),
    ).fetchone()
    if sub is None:
        # Strict isolation: return 403/404 so students cannot probe other students' files
        abort(403)
    path = _safe_folder_path("SUBMISSIONS_FOLDER", sub["stored_filename"])
    if not path.is_file():
        abort(404)
    return send_file(
        path,
        as_attachment=True,
        download_name=sanitize_download_filename(sub["original_filename"], "submission"),
        mimetype=sub["content_type"] or "application/octet-stream",
    )


# ---------------------------------------------------------------------------
# 3. Announcements & Mentor Messages
# ---------------------------------------------------------------------------

@student_v2_bp.route("/announcements")
@student_required
def announcements() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    rows = db.execute(
        """
        SELECT a.*, ar.is_read, ar.read_at
        FROM announcement_recipients ar
        JOIN announcements a ON a.id = ar.announcement_id
        WHERE ar.user_id = ? AND a.status = 'Published'
        ORDER BY a.is_pinned DESC, a.created_at DESC, a.id DESC
        """,
        (uid,),
    ).fetchall()
    messages = db.execute(
        """
        SELECT dm.*, u.name AS sender_name
        FROM direct_messages dm
        JOIN users u ON u.id = dm.sender_id
        WHERE dm.recipient_id = ?
        ORDER BY dm.created_at DESC, dm.id DESC
        """,
        (uid,),
    ).fetchall()
    # Mark announcements and direct messages read on view
    db.execute(
        "UPDATE announcement_recipients SET is_read = 1, read_at = COALESCE(read_at, ?) WHERE user_id = ? AND is_read = 0",
        (now_ist_iso(), uid),
    )
    db.execute("UPDATE direct_messages SET is_read = 1 WHERE recipient_id = ? AND is_read = 0", (uid,))
    db.commit()
    return render_template("student/announcements.html", announcements=rows, messages=messages)


@student_v2_bp.route("/announcements/reply", methods=["POST"])
@student_required
def reply_to_mentor() -> Any:
    """Two-way academic messaging: student replies directly to the sole Mentor/ADMIN."""
    db = database.get_db()
    uid = int(g.user["id"])
    admin_row = db.execute("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
    if admin_row is None:
        flash("No mentor account is currently available.", "error")
        return redirect(url_for("student_v2.announcements"))
    subject = (request.form.get("subject") or "").strip()[:160]
    body = (request.form.get("body") or "").strip()[:2000]
    if not subject or not body:
        flash("Subject and message content are required.", "error")
        return redirect(url_for("student_v2.announcements"))
    cur = db.execute(
        "INSERT INTO direct_messages (sender_id, recipient_id, subject, body, created_at) VALUES (?, ?, ?, ?, ?)",
        (uid, int(admin_row["id"]), subject, body, now_ist_iso()),
    )
    create_notification(
        db, int(admin_row["id"]), "message",
        f"Student Message: {subject[:80]}",
        f"{g.user['name']}: {body[:160]}",
        dedupe_key=f"stu_msg:{cur.lastrowid}:admin",
        link_url="/admin/messages",
    )
    log_audit(
        db, uid, "STUDENT", "student_message_sent", "message",
        f"Student id={uid} sent academic message to mentor.", int(cur.lastrowid), request.remote_addr,
    )
    db.commit()
    flash("Message sent to your mentor.", "success")
    return redirect(url_for("student_v2.announcements"))


@student_v2_bp.route("/profile/export-data")
@student_required
def export_personal_data() -> Any:
    """GDPR/institutional data portability JSON export (strictly owner-scoped, zero credentials)."""
    db = database.get_db()
    uid = int(g.user["id"])
    profile = db.execute(
        "SELECT id, name, email, role, usn, department, semester, section, last_login_at, created_at FROM users WHERE id = ?",
        (uid,),
    ).fetchone()
    enrollments = [
        dict(r)
        for r in db.execute(
            """
            SELECT s.name, s.code, se.status, se.enrolled_at
            FROM subject_enrollments se JOIN academic_subjects s ON s.id = se.subject_id
            WHERE se.student_id = ?
            """,
            (uid,),
        ).fetchall()
    ]
    assignments = [
        dict(r)
        for r in db.execute(
            """
            SELECT oa.id, oa.title, oa.deadline_date, oa.deadline_time,
                   ar.custom_deadline_date, ar.custom_deadline_time, ar.progress_status
            FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id
            WHERE ar.student_id = ?
            """,
            (uid,),
        ).fetchall()
    ]
    submissions = [
        dict(r)
        for r in db.execute(
            """
            SELECT id, assignment_id, version_number, original_filename, file_size,
                   file_type, sha256_hash, submitted_at, is_late, evaluation_status, marks, feedback
            FROM submissions WHERE student_id = ? ORDER BY submitted_at DESC
            """,
            (uid,),
        ).fetchall()
    ]
    extensions = [
        dict(r)
        for r in db.execute(
            "SELECT id, assignment_id, requested_date, requested_time, reason, status, granted_date, granted_time, mentor_note, created_at FROM extension_requests WHERE student_id = ?",
            (uid,),
        ).fetchall()
    ]
    log_audit(
        db, uid, "STUDENT", "personal_data_exported", "user",
        f"Student id={uid} exported personal academic data JSON.", uid, request.remote_addr,
    )
    db.commit()
    resp = jsonify(
        {
            "exported_at_ist": now_ist_iso(),
            "profile": dict(profile) if profile else {},
            "enrollments": enrollments,
            "official_assignments": assignments,
            "submissions": submissions,
            "extension_requests": extensions,
        }
    )
    resp.headers["Content-Disposition"] = 'attachment; filename="my_academic_data.json"'
    return resp


# ---------------------------------------------------------------------------
# 4. Student Profile & Password Change
# ---------------------------------------------------------------------------

@student_v2_bp.route("/profile", methods=["GET", "POST"])
@student_required
def profile() -> Any:
    db = database.get_db()
    uid = int(g.user["id"])
    if request.method == "POST":
        action = request.form.get("action") or "profile"
        if action == "password":
            current_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            confirm_pw = request.form.get("confirm_password") or ""
            row = db.execute("SELECT password_hash FROM users WHERE id = ?", (uid,)).fetchone()
            valid, _ = verify_password(row["password_hash"], current_pw)
            if not valid:
                flash("Current password is incorrect.", "error")
                return redirect(url_for("student_v2.profile"))
            ok, errs, _ = check_password_strength(new_pw)
            if not ok:
                for e in errs:
                    flash(e, "error")
                return redirect(url_for("student_v2.profile"))
            if new_pw != confirm_pw:
                flash("New passwords do not match.", "error")
                return redirect(url_for("student_v2.profile"))
            db.execute(
                "UPDATE users SET password_hash = ?, session_version = session_version + 1, updated_at = ? WHERE id = ?",
                (hash_password(new_pw), now_ist_iso(), uid),
            )
            new_ver = int(db.execute("SELECT session_version FROM users WHERE id = ?", (uid,)).fetchone()["session_version"])
            session["session_version"] = new_ver
            log_audit(db, uid, "STUDENT", "password_changed", "user", f"Student id={uid} changed password.", uid, request.remote_addr)
            db.commit()
            flash("Password updated securely.", "success")
            return redirect(url_for("student_v2.profile"))

        # Profile update (NOTE: role CANNOT be changed here!)
        name = (request.form.get("name") or "").strip()
        usn = (request.form.get("usn") or "").strip().upper()
        department = (request.form.get("department") or "").strip()
        semester_raw = (request.form.get("semester") or "").strip()
        section = (request.form.get("section") or "").strip().upper()
        new_email_raw = (request.form.get("email") or "").strip()

        cur_user = db.execute("SELECT email FROM users WHERE id = ?", (uid,)).fetchone()
        email_to_save = cur_user["email"]
        if new_email_raw and new_email_raw.lower() != (cur_user["email"] or "").lower():
            ok, norm_email, err = validate_registration_email(new_email_raw)
            if not ok:
                flash(err, "error")
                return redirect(url_for("student_v2.profile"))
            email_to_save = norm_email

        if not name:
            flash("Full name is required.", "error")
            return redirect(url_for("student_v2.profile"))
        semester = int(semester_raw) if semester_raw.isdigit() and 1 <= int(semester_raw) <= 12 else None

        try:
            db.execute(
                """
                UPDATE users
                SET name = ?, email = ?, usn = ?, department = ?, semester = ?, section = ?, updated_at = ?
                WHERE id = ?
                """,
                (name[:100], email_to_save, usn[:30] or None, department[:80] or None, semester, section[:20] or None, now_ist_iso(), uid),
            )
            db.commit()
            flash("Profile updated successfully.", "success")
        except sqlite3.IntegrityError:
            flash("That email address or USN is already registered to another student.", "error")
        return redirect(url_for("student_v2.profile"))

    user = db.execute(
        "SELECT id, name, email, role, usn, department, semester, section, last_login_at, created_at FROM users WHERE id = ?",
        (uid,),
    ).fetchone()
    fields = [user["name"], user["email"], user["usn"], user["department"], user["semester"], user["section"]]
    completion = round((sum(1 for f in fields if f) * 100) / len(fields))
    return render_template("student/profile.html", profile=user, completion=completion)


# ---------------------------------------------------------------------------
# 5. Student Official Academic Analytics
# ---------------------------------------------------------------------------

@student_v2_bp.route("/student/analytics")
@student_required
def official_analytics() -> Any:
    db = database.get_db()
    data = build_student_official_analytics(db, int(g.user["id"]))
    return render_template("student/analytics.html", data=data)


# ---------------------------------------------------------------------------
# 6. Global Academic Search (strictly role- and ownership-scoped)
# ---------------------------------------------------------------------------

@student_v2_bp.route("/search")
@login_required
def global_search() -> Any:
    db = database.get_db()
    q = (request.args.get("q") or "").strip()
    like = f"%{escape_like(q)}%"
    uid = int(g.user["id"])
    role = (g.user["role"] or "STUDENT").upper()

    results: dict[str, list[Any]] = {"official_assignments": [], "official_subjects": [], "students": [], "announcements": [], "personal_assignments": []}
    if q:
        if role == "ADMIN":
            results["students"] = db.execute(
                "SELECT id, name, usn, email, department, semester, section FROM users WHERE role = 'STUDENT' AND (name LIKE ? ESCAPE '\\' OR COALESCE(usn,'') LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\') LIMIT 10",
                (like, like, like),
            ).fetchall()
            results["official_subjects"] = db.execute(
                "SELECT id, name, code, status FROM academic_subjects WHERE name LIKE ? ESCAPE '\\' OR code LIKE ? ESCAPE '\\' LIMIT 10",
                (like, like),
            ).fetchall()
            results["official_assignments"] = db.execute(
                "SELECT oa.id, oa.title, oa.deadline_date, oa.status, s.name AS subject_name FROM official_assignments oa JOIN academic_subjects s ON s.id = oa.subject_id WHERE oa.title LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\' LIMIT 10",
                (like, like),
            ).fetchall()
            results["announcements"] = db.execute(
                "SELECT id, title, priority, created_at FROM announcements WHERE title LIKE ? ESCAPE '\\' OR body LIKE ? ESCAPE '\\' LIMIT 8",
                (like, like),
            ).fetchall()
        else:
            results["official_subjects"] = db.execute(
                "SELECT s.id, s.name, s.code FROM subject_enrollments se JOIN academic_subjects s ON s.id = se.subject_id WHERE se.student_id = ? AND se.status = 'Active' AND (s.name LIKE ? ESCAPE '\\' OR s.code LIKE ? ESCAPE '\\') LIMIT 10",
                (uid, like, like),
            ).fetchall()
            results["official_assignments"] = db.execute(
                "SELECT oa.id, oa.title, oa.deadline_date, s.name AS subject_name FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id JOIN academic_subjects s ON s.id = oa.subject_id WHERE ar.student_id = ? AND oa.status = 'Published' AND (oa.title LIKE ? ESCAPE '\\' OR s.name LIKE ? ESCAPE '\\') LIMIT 10",
                (uid, like, like),
            ).fetchall()
            results["announcements"] = db.execute(
                "SELECT a.id, a.title, a.priority, a.created_at FROM announcement_recipients ar JOIN announcements a ON a.id = ar.announcement_id WHERE ar.user_id = ? AND a.status = 'Published' AND (a.title LIKE ? ESCAPE '\\' OR a.body LIKE ? ESCAPE '\\') LIMIT 8",
                (uid, like, like),
            ).fetchall()
            results["personal_assignments"] = db.execute(
                "SELECT a.id, a.title, a.due_date, s.subject_name FROM assignments a JOIN subjects s ON s.id = a.subject_id WHERE a.user_id = ? AND (a.title LIKE ? ESCAPE '\\' OR s.subject_name LIKE ? ESCAPE '\\') LIMIT 10",
                (uid, like, like),
            ).fetchall()
    return render_template("search.html", query=q, results=results, is_admin=(role == "ADMIN"))
