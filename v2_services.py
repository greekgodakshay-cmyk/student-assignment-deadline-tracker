"""V2.0 Institutional Academic Management domain services.

Includes:
- Institutional audit logging (zero passwords/hashes/financial figures/file contents)
- Notification helper (deduplicated & role-safe)
- Subject enrollment helpers (prevent duplicates, preserve history)
- Official assignment distribution & recipient materialization
- Submission workflow & server-side lateness calculation (Asia/Kolkata)
- Mentor & Student academic analytics (strictly separating completion % and marks)
- Personal Budget & Expense Tracker calculations (integer paise — zero float drift!)
"""

from __future__ import annotations

import calendar
import sqlite3
import statistics
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional, Tuple

from security import ics_escape
from time_utils import is_past_deadline, now_ist, now_ist_iso, parse_deadline_ist, today_ist

EXPENSE_CATEGORIES = (
    "Food",
    "Travel",
    "College",
    "Books",
    "Stationery",
    "Gym",
    "Personal",
    "Entertainment",
    "Subscriptions",
    "Shopping",
    "Hostel / Rent",
    "Other",
)

INCOME_CATEGORIES = (
    "Pocket money",
    "Scholarship",
    "Freelancing",
    "Part-time work",
    "Other",
)

QUALIFYING_SUBMISSION_STATUSES = (
    "Submitted",
    "Under Review",
    "Evaluated",
    "Resubmitted",
)

SUBJECT_COLORS = (
    "#C9A44C",
    "#26734D",
    "#2B5F8F",
    "#8A4F7D",
    "#A51D35",
    "#5C6B73",
    "#B86B27",
)

SUBJECT_ICONS = ("book", "code", "cpu", "database", "network", "layers", "flask", "compass")


# ---------------------------------------------------------------------------
# Audit & Notification helpers
# ---------------------------------------------------------------------------

def log_audit(
    db: sqlite3.Connection,
    actor_id: Optional[int],
    actor_role: Optional[str],
    action: str,
    entity_type: str,
    summary: str,
    entity_id: Optional[int] = None,
    ip_address: Optional[str] = None,
) -> None:
    """Record an institutional audit entry.

    SECURITY: Never pass plaintext passwords, password hashes, financial values,
    or full uploaded document contents in `summary`.
    """
    db.execute(
        """
        INSERT INTO audit_logs (actor_id, actor_role, action, entity_type, entity_id, summary, ip_address)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            actor_id,
            (actor_role or "SYSTEM").upper(),
            action[:80],
            entity_type[:60],
            entity_id,
            summary[:350],
            (ip_address or "")[:64] or None,
        ),
    )


def create_notification(
    db: sqlite3.Connection,
    user_id: int,
    kind: str,
    title: str,
    message: str,
    dedupe_key: str,
    link_url: Optional[str] = None,
    assignment_id: Optional[int] = None,
) -> bool:
    """Insert a deduplicated notification for a user. Returns True if newly created."""
    cursor = db.execute(
        """
        INSERT OR IGNORE INTO notifications
            (user_id, assignment_id, kind, title, message, link_url, dedupe_key)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, assignment_id, kind, title[:180], message[:320], link_url, dedupe_key[:180]),
    )
    return cursor.rowcount > 0


# ---------------------------------------------------------------------------
# Enrollment & Official Assignment Distribution
# ---------------------------------------------------------------------------

def enroll_students(
    db: sqlite3.Connection,
    subject_id: int,
    student_ids: list[int],
    actor_id: int,
    notify: bool = True,
) -> int:
    """Enroll students into an institutional subject idempotently, preserving history."""
    subj = db.execute(
        "SELECT id, name, code FROM academic_subjects WHERE id = ?",
        (subject_id,),
    ).fetchone()
    if subj is None:
        return 0

    changed = 0
    for sid in set(student_ids):
        student = db.execute(
            "SELECT id FROM users WHERE id = ? AND role = 'STUDENT'",
            (sid,),
        ).fetchone()
        if student is None:
            continue

        existing = db.execute(
            "SELECT id, status FROM subject_enrollments WHERE subject_id = ? AND student_id = ?",
            (subject_id, sid),
        ).fetchone()

        if existing is None:
            db.execute(
                """
                INSERT INTO subject_enrollments (subject_id, student_id, status, enrolled_by, enrolled_at)
                VALUES (?, ?, 'Active', ?, ?)
                """,
                (subject_id, sid, actor_id, now_ist_iso()),
            )
            changed += 1
        elif existing["status"] != "Active":
            db.execute(
                """
                UPDATE subject_enrollments
                SET status = 'Active', removed_at = NULL, enrolled_by = ?, enrolled_at = ?
                WHERE id = ?
                """,
                (actor_id, now_ist_iso(), existing["id"]),
            )
            changed += 1
        else:
            continue

        if notify:
            create_notification(
                db,
                sid,
                "enrollment",
                f"Enrolled: {subj['name']} ({subj['code']})",
                f"You have been enrolled in {subj['name']} ({subj['code']}).",
                dedupe_key=f"enroll:{subject_id}:{sid}:{now_ist_iso()[:16]}",
                link_url="/my-subjects",
            )
    return changed


def distribute_official_assignment(
    db: sqlite3.Connection,
    assignment_id: int,
    student_ids: list[int],
    notify: bool = True,
) -> int:
    """Assign a published official assignment to target students and notify them."""
    asg = db.execute(
        """
        SELECT oa.*, s.name AS subject_name, s.code AS subject_code
        FROM official_assignments oa
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE oa.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if asg is None:
        return 0

    added = 0
    for sid in set(student_ids):
        student = db.execute(
            "SELECT id FROM users WHERE id = ? AND role = 'STUDENT'",
            (sid,),
        ).fetchone()
        if student is None:
            continue

        cursor = db.execute(
            """
            INSERT OR IGNORE INTO assignment_recipients
                (assignment_id, student_id, progress_status, assigned_at, updated_at)
            VALUES (?, ?, 'Assigned', ?, ?)
            """,
            (assignment_id, sid, now_ist_iso(), now_ist_iso()),
        )
        if cursor.rowcount > 0:
            added += 1
            if notify and asg["status"] == "Published":
                create_notification(
                    db,
                    sid,
                    "official_assignment",
                    f"New Assignment: {asg['title']}",
                    f"{asg['subject_name']} — due {asg['deadline_date']} at {asg['deadline_time']} IST.",
                    dedupe_key=f"official_asg:{assignment_id}:{sid}",
                    link_url=f"/my-assignments/{assignment_id}",
                )
    return added


# ---------------------------------------------------------------------------
# Submission Status & Analytics Helpers
# ---------------------------------------------------------------------------

def get_latest_submission_map(
    db: sqlite3.Connection,
    assignment_id: Optional[int] = None,
    student_id: Optional[int] = None,
) -> dict[tuple[int, int], sqlite3.Row]:
    """Return latest submission row keyed by (assignment_id, student_id)."""
    clauses = []
    params: list[Any] = []
    if assignment_id is not None:
        clauses.append("s.assignment_id = ?")
        params.append(assignment_id)
    if student_id is not None:
        clauses.append("s.student_id = ?")
        params.append(student_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(
        f"""
        SELECT s.*
        FROM submissions s
        INNER JOIN (
            SELECT assignment_id, student_id, MAX(version_number) AS max_ver
            FROM submissions
            GROUP BY assignment_id, student_id
        ) latest
            ON latest.assignment_id = s.assignment_id
           AND latest.student_id = s.student_id
           AND latest.max_ver = s.version_number
        {where}
        """,
        params,
    ).fetchall()
    return {(int(r["assignment_id"]), int(r["student_id"])): r for r in rows}


def get_student_official_summary(db: sqlite3.Connection, student_id: int) -> dict[str, Any]:
    """Compute official academic completion & mark metrics for a single student.

    Definition (consistent across all Mentor and Student screens):
      completion_pct = distinct assigned published tasks with a qualifying submission
                       / total applicable published assignments * 100
    Multiple submission versions never count more than once.
    Marks are kept strictly separate from completion percentage.
    """
    rows = db.execute(
        """
        SELECT ar.assignment_id, ar.progress_status,
               oa.title,
               COALESCE(ar.custom_deadline_date, oa.deadline_date) AS deadline_date,
               COALESCE(ar.custom_deadline_time, oa.deadline_time) AS deadline_time,
               oa.max_marks, oa.subject_id, s.name AS subject_name, s.code AS subject_code
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE ar.student_id = ? AND oa.status = 'Published'
        """,
        (student_id,),
    ).fetchall()

    latest_map = get_latest_submission_map(db, student_id=student_id)
    ref_now = now_ist()

    total_assigned = len(rows)
    submitted_distinct = 0
    evaluated = 0
    in_progress = 0
    pending = 0
    overdue = 0
    on_time = 0
    late = 0
    returned_revision = 0
    marks_obtained = 0.0
    marks_possible = 0.0

    for row in rows:
        aid = int(row["assignment_id"])
        sub = latest_map.get((aid, student_id))
        past_dl = is_past_deadline(row["deadline_date"], row["deadline_time"], reference=ref_now)

        if sub is not None:
            if sub["evaluation_status"] == "Returned for Revision":
                returned_revision += 1
                if past_dl:
                    overdue += 1
            else:
                submitted_distinct += 1
                if sub["is_late"]:
                    late += 1
                else:
                    on_time += 1
                if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                    evaluated += 1
                    marks_obtained += float(sub["marks"])
                    marks_possible += float(row["max_marks"])
        else:
            if row["progress_status"] == "In Progress":
                in_progress += 1
            else:
                pending += 1
            if past_dl:
                overdue += 1

    completion_pct = round((submitted_distinct * 100.0) / total_assigned, 1) if total_assigned > 0 else 0.0
    on_time_pct = round((on_time * 100.0) / submitted_distinct, 1) if submitted_distinct > 0 else 0.0
    late_pct = round((late * 100.0) / submitted_distinct, 1) if submitted_distinct > 0 else 0.0
    avg_marks_pct = round((marks_obtained * 100.0) / marks_possible, 1) if marks_possible > 0 else None

    return {
        "total_assigned": total_assigned,
        "submitted": submitted_distinct,
        "evaluated": evaluated,
        "pending": pending,
        "in_progress": in_progress,
        "overdue": overdue,
        "returned_revision": returned_revision,
        "on_time": on_time,
        "late": late,
        "on_time_pct": on_time_pct,
        "late_pct": late_pct,
        "completion_pct": completion_pct,
        "avg_marks_pct": avg_marks_pct,
        "marks_obtained": round(marks_obtained, 2),
        "marks_possible": round(marks_possible, 2),
    }


def _empty_student_summary() -> dict[str, Any]:
    return {
        "total_assigned": 0,
        "submitted": 0,
        "evaluated": 0,
        "pending": 0,
        "in_progress": 0,
        "overdue": 0,
        "returned_revision": 0,
        "on_time": 0,
        "late": 0,
        "on_time_pct": 0.0,
        "late_pct": 0.0,
        "completion_pct": 0.0,
        "avg_marks_pct": None,
        "marks_obtained": 0.0,
        "marks_possible": 0.0,
        "enrolled_subjects": 0,
    }


def get_all_student_official_summaries(
    db: sqlite3.Connection,
    recipient_rows: Optional[list[sqlite3.Row]] = None,
    latest_map: Optional[dict[tuple[int, int], sqlite3.Row]] = None,
    ref_now: Optional[datetime] = None,
) -> dict[int, dict[str, Any]]:
    """Batch-compute official academic summaries for ALL students in O(1) SQL queries.

    Eliminates N+1 queries on Mentor Dashboard and Student Directory at scale.
    """
    ref = ref_now or now_ist()
    if recipient_rows is None:
        recipient_rows = db.execute(
            """
            SELECT ar.assignment_id, ar.student_id, ar.progress_status,
                   COALESCE(ar.custom_deadline_date, oa.deadline_date) AS deadline_date,
                   COALESCE(ar.custom_deadline_time, oa.deadline_time) AS deadline_time,
                   oa.max_marks, oa.subject_id
            FROM assignment_recipients ar
            JOIN official_assignments oa ON oa.id = ar.assignment_id
            JOIN users u ON u.id = ar.student_id AND u.role = 'STUDENT'
            WHERE oa.status = 'Published'
            """
        ).fetchall()
    if latest_map is None:
        latest_map = get_latest_submission_map(db)

    subj_counts = {
        int(r["student_id"]): int(r["cnt"])
        for r in db.execute(
            "SELECT student_id, COUNT(*) AS cnt FROM subject_enrollments WHERE status = 'Active' GROUP BY student_id"
        ).fetchall()
    }

    buckets: dict[int, dict[str, Any]] = {}
    for sid, cnt in subj_counts.items():
        s = _empty_student_summary()
        s["enrolled_subjects"] = cnt
        buckets[sid] = s

    for row in recipient_rows:
        sid = int(row["student_id"])
        aid = int(row["assignment_id"])
        b = buckets.get(sid)
        if b is None:
            b = _empty_student_summary()
            b["enrolled_subjects"] = subj_counts.get(sid, 0)
            buckets[sid] = b

        b["total_assigned"] += 1
        sub = latest_map.get((aid, sid))
        past_dl = is_past_deadline(row["deadline_date"], row["deadline_time"], reference=ref)

        if sub is not None:
            if sub["evaluation_status"] == "Returned for Revision":
                b["returned_revision"] += 1
                if past_dl:
                    b["overdue"] += 1
            else:
                b["submitted"] += 1
                if sub["is_late"]:
                    b["late"] += 1
                else:
                    b["on_time"] += 1
                if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                    b["evaluated"] += 1
                    b["marks_obtained"] += float(sub["marks"])
                    b["marks_possible"] += float(row["max_marks"])
        else:
            if row["progress_status"] == "In Progress":
                b["in_progress"] += 1
            else:
                b["pending"] += 1
            if past_dl:
                b["overdue"] += 1

    for b in buckets.values():
        total = b["total_assigned"]
        submitted = b["submitted"]
        possible = b["marks_possible"]
        b["completion_pct"] = round((submitted * 100.0) / total, 1) if total > 0 else 0.0
        b["on_time_pct"] = round((b["on_time"] * 100.0) / submitted, 1) if submitted > 0 else 0.0
        b["late_pct"] = round((b["late"] * 100.0) / submitted, 1) if submitted > 0 else 0.0
        b["avg_marks_pct"] = round((b["marks_obtained"] * 100.0) / possible, 1) if possible > 0 else None
        b["marks_obtained"] = round(b["marks_obtained"], 2)
        b["marks_possible"] = round(b["marks_possible"], 2)

    return buckets


def compute_assignment_score_stats(recipients: list[dict[str, Any]], max_marks: float) -> dict[str, Any]:
    """Compute enterprise grading & timeliness analytics for a single official assignment."""
    total = len(recipients)
    submitted = 0
    on_time = 0
    late = 0
    overdue = 0
    evaluated_scores: list[float] = []
    buckets = [
        {"label": "0-39%", "count": 0},
        {"label": "40-59%", "count": 0},
        {"label": "60-74%", "count": 0},
        {"label": "75-89%", "count": 0},
        {"label": "90-100%", "count": 0},
    ]

    safe_max = float(max_marks) if max_marks and float(max_marks) > 0 else 100.0
    for r in recipients:
        sub = r.get("submission")
        if r.get("is_overdue"):
            overdue += 1
        if sub is not None and sub["evaluation_status"] != "Returned for Revision":
            submitted += 1
            if sub["is_late"]:
                late += 1
            else:
                on_time += 1
            if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                score = float(sub["marks"])
                evaluated_scores.append(score)
                pct = max(0.0, min(100.0, (score * 100.0) / safe_max))
                if pct < 40:
                    buckets[0]["count"] += 1
                elif pct < 60:
                    buckets[1]["count"] += 1
                elif pct < 75:
                    buckets[2]["count"] += 1
                elif pct < 90:
                    buckets[3]["count"] += 1
                else:
                    buckets[4]["count"] += 1

    mean_score = round(statistics.mean(evaluated_scores), 2) if evaluated_scores else None
    median_score = round(statistics.median(evaluated_scores), 2) if evaluated_scores else None
    min_score = round(min(evaluated_scores), 2) if evaluated_scores else None
    max_score = round(max(evaluated_scores), 2) if evaluated_scores else None
    std_dev = round(statistics.pstdev(evaluated_scores), 2) if len(evaluated_scores) > 1 else (0.0 if evaluated_scores else None)
    max_bucket = max((b["count"] for b in buckets), default=1) or 1

    return {
        "total_recipients": total,
        "submitted": submitted,
        "pending": max(0, total - submitted),
        "submission_rate_pct": round((submitted * 100.0) / total, 1) if total > 0 else 0.0,
        "on_time": on_time,
        "late": late,
        "overdue": overdue,
        "evaluated_count": len(evaluated_scores),
        "mean_score": mean_score,
        "median_score": median_score,
        "min_score": min_score,
        "max_score": max_score,
        "std_dev": std_dev,
        "distribution": buckets,
        "max_bucket": max_bucket,
    }


def compute_student_risk_profile(
    summary: dict[str, Any],
    pending_extensions: int = 0,
) -> dict[str, Any]:
    """Deterministic, explainable Academic Risk Index (0-100) for early intervention."""
    total = int(summary.get("total_assigned", 0))
    if total == 0:
        return {"score": 0, "tier": "Low", "factors": ["No published assignments allocated yet."]}

    score = 0
    factors: list[str] = []

    overdue = int(summary.get("overdue", 0))
    if overdue > 0:
        pts = min(40, overdue * 18)
        score += pts
        factors.append(f"{overdue} overdue assignment(s) (+{pts})")

    completion_pct = float(summary.get("completion_pct", 0.0))
    if completion_pct < 80:
        pts = min(30, round((80.0 - completion_pct) * 0.4))
        if pts > 0:
            score += pts
            factors.append(f"Completion rate at {completion_pct}% (+{pts})")

    late_pct = float(summary.get("late_pct", 0.0))
    if late_pct >= 20:
        pts = min(15, round(late_pct * 0.2))
        score += pts
        factors.append(f"Late submission ratio {late_pct}% (+{pts})")

    avg_marks = summary.get("avg_marks_pct")
    if avg_marks is not None and float(avg_marks) < 60:
        pts = min(15, round((60.0 - float(avg_marks)) * 0.35))
        if pts > 0:
            score += pts
            factors.append(f"Average marks {avg_marks}% below 60% (+{pts})")

    rev = int(summary.get("returned_revision", 0))
    if rev > 0:
        pts = min(10, rev * 5)
        score += pts
        factors.append(f"{rev} returned for revision (+{pts})")

    if pending_extensions > 0:
        factors.append(f"{pending_extensions} pending extension request(s)")

    score = max(0, min(100, score))
    if score >= 65:
        tier = "Critical"
    elif score >= 40:
        tier = "High"
    elif score >= 20:
        tier = "Moderate"
    else:
        tier = "Low"
    if not factors:
        factors.append("All coursework on track.")
    return {"score": score, "tier": tier, "factors": factors}


def build_risk_leaderboard(
    db: sqlite3.Connection,
    summary_map: Optional[dict[int, dict[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Return active students ranked by Academic Risk Index (highest first)."""
    if summary_map is None:
        summary_map = get_all_student_official_summaries(db)
    ext_counts = {
        int(r["student_id"]): int(r["cnt"])
        for r in db.execute(
            "SELECT student_id, COUNT(*) AS cnt FROM extension_requests WHERE status = 'Pending' GROUP BY student_id"
        ).fetchall()
    }
    rows = db.execute(
        "SELECT id, name, usn, email, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1"
    ).fetchall()
    out = []
    for r in rows:
        sid = int(r["id"])
        sm = summary_map.get(sid, _empty_student_summary())
        risk = compute_student_risk_profile(sm, pending_extensions=ext_counts.get(sid, 0))
        out.append({**dict(r), **sm, "risk_score": risk["score"], "risk_tier": risk["tier"], "risk_factors": risk["factors"]})
    out.sort(key=lambda x: (-x["risk_score"], -x["overdue"], x["name"].lower()))
    return out


def build_budget_goals(db: sqlite3.Connection, user_id: int) -> list[dict[str, Any]]:
    """Fetch student-only savings goals formatted with exact integer paise."""
    rows = db.execute(
        "SELECT * FROM budget_goals WHERE user_id = ? ORDER BY status ASC, id DESC",
        (user_id,),
    ).fetchall()
    items = []
    for r in rows:
        target = int(r["target_paise"])
        saved = int(r["saved_paise"])
        pct = min(100, round((saved * 100.0) / target)) if target > 0 else 0
        rem = max(0, target - saved)
        items.append(
            {
                **dict(r),
                "target_label": format_inr(target),
                "saved_label": format_inr(saved),
                "remaining_label": format_inr(rem),
                "progress_pct": pct,
            }
        )
    return items


def build_ics_calendar(events: list[dict[str, Any]], calendar_name: str = "Assignment Tracker Deadlines") -> str:
    """Generate an RFC 5545 compliant iCalendar (.ics) file strictly offline."""
    now_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Student Assignment Tracker//Enterprise V2.1//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{ics_escape(calendar_name)}",
        "X-WR-TIMEZONE:Asia/Kolkata",
    ]
    for ev in events:
        dl = parse_deadline_ist(ev["deadline_date"], ev.get("deadline_time") or "23:59")
        if dl is None:
            continue
        start_utc = (dl - timedelta(hours=1)).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        end_utc = dl.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        uid_val = f"sat-{ev['uid']}@local.academic"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid_val}",
                f"DTSTAMP:{now_utc}",
                f"DTSTART:{start_utc}",
                f"DTEND:{end_utc}",
                f"SUMMARY:{ics_escape(ev['title'])}",
                f"DESCRIPTION:{ics_escape(ev.get('description') or '')}",
                f"CATEGORIES:{ics_escape(ev.get('category') or 'Academic')}",
                "STATUS:CONFIRMED",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def build_mentor_dashboard_data(db: sqlite3.Connection) -> dict[str, Any]:
    """Compute institutional summary cards and analytics for Mentor Dashboard.

    Strictly excludes personal financial records and personal student tasks.
    """
    ref_now = now_ist()
    today_str = ref_now.date().isoformat()
    week_end_str = (ref_now.date() + timedelta(days=7)).isoformat()

    total_students = int(
        db.execute("SELECT COUNT(*) FROM users WHERE role = 'STUDENT'").fetchone()[0]
    )
    active_students = int(
        db.execute("SELECT COUNT(*) FROM users WHERE role = 'STUDENT' AND is_active = 1").fetchone()[0]
    )
    total_subjects = int(
        db.execute("SELECT COUNT(*) FROM academic_subjects WHERE status = 'Active'").fetchone()[0]
    )
    total_assignments = int(
        db.execute("SELECT COUNT(*) FROM official_assignments WHERE status = 'Published'").fetchone()[0]
    )
    draft_assignments = int(
        db.execute("SELECT COUNT(*) FROM official_assignments WHERE status = 'Draft'").fetchone()[0]
    )

    recipient_rows = db.execute(
        """
        SELECT ar.assignment_id, ar.student_id, ar.progress_status,
               oa.title,
               COALESCE(ar.custom_deadline_date, oa.deadline_date) AS deadline_date,
               COALESCE(ar.custom_deadline_time, oa.deadline_time) AS deadline_time,
               oa.max_marks, oa.subject_id, s.name AS subject_name, s.code AS subject_code
        FROM assignment_recipients ar
        JOIN official_assignments oa ON oa.id = ar.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        JOIN users u ON u.id = ar.student_id AND u.role = 'STUDENT'
        WHERE oa.status = 'Published'
        """
    ).fetchall()

    latest_map = get_latest_submission_map(db)

    pending_submissions = 0
    received_submissions = 0
    overdue_submissions = 0
    awaiting_evaluation = 0
    on_time_count = 0
    late_count = 0
    marks_obtained = 0.0
    marks_possible = 0.0

    for row in recipient_rows:
        key = (int(row["assignment_id"]), int(row["student_id"]))
        sub = latest_map.get(key)
        past_dl = is_past_deadline(row["deadline_date"], row["deadline_time"], reference=ref_now)
        if sub is not None and sub["evaluation_status"] != "Returned for Revision":
            received_submissions += 1
            if sub["is_late"]:
                late_count += 1
            else:
                on_time_count += 1
            if sub["evaluation_status"] in ("Submitted", "Under Review"):
                awaiting_evaluation += 1
            if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                marks_obtained += float(sub["marks"])
                marks_possible += float(row["max_marks"])
        else:
            pending_submissions += 1
            if past_dl:
                overdue_submissions += 1

    total_allocations = len(recipient_rows)
    avg_completion = round((received_submissions * 100.0) / total_allocations, 1) if total_allocations > 0 else 0.0
    on_time_pct = round((on_time_count * 100.0) / received_submissions, 1) if received_submissions > 0 else 0.0
    late_pct = round((late_count * 100.0) / received_submissions, 1) if received_submissions > 0 else 0.0
    avg_marks_pct = round((marks_obtained * 100.0) / marks_possible, 1) if marks_possible > 0 else None

    upcoming_deadlines = db.execute(
        """
        SELECT oa.*, s.name AS subject_name, s.code AS subject_code, s.color AS subject_color,
               (SELECT COUNT(*) FROM assignment_recipients ar WHERE ar.assignment_id = oa.id) AS recipient_count,
               (SELECT COUNT(DISTINCT sub.student_id) FROM submissions sub
                WHERE sub.assignment_id = oa.id AND sub.evaluation_status != 'Returned for Revision') AS submitted_count
        FROM official_assignments oa
        JOIN academic_subjects s ON s.id = oa.subject_id
        WHERE oa.status = 'Published' AND oa.deadline_date >= ? AND oa.deadline_date <= ?
        ORDER BY oa.deadline_date ASC, oa.deadline_time ASC
        LIMIT 6
        """,
        (today_str, week_end_str),
    ).fetchall()

    recent_submissions = db.execute(
        """
        SELECT sub.*, u.name AS student_name, u.usn AS student_usn,
               oa.title AS assignment_title, oa.max_marks,
               s.name AS subject_name, s.code AS subject_code
        FROM submissions sub
        JOIN users u ON u.id = sub.student_id
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        JOIN academic_subjects s ON s.id = oa.subject_id
        ORDER BY sub.submitted_at DESC, sub.id DESC
        LIMIT 8
        """
    ).fetchall()

    # Subject-wise completion overview
    subjects = db.execute(
        """
        SELECT s.*,
               (SELECT COUNT(*) FROM subject_enrollments se WHERE se.subject_id = s.id AND se.status = 'Active') AS enrolled_count,
               (SELECT COUNT(*) FROM official_assignments oa WHERE oa.subject_id = s.id AND oa.status = 'Published') AS assignment_count
        FROM academic_subjects s
        WHERE s.status = 'Active'
        ORDER BY LOWER(s.name) ASC
        """
    ).fetchall()

    subject_overview = []
    for subj in subjects:
        sid = int(subj["id"])
        s_alloc = [r for r in recipient_rows if int(r["subject_id"]) == sid]
        s_done = 0
        s_marks_obt = 0.0
        s_marks_pos = 0.0
        for r in s_alloc:
            sub = latest_map.get((int(r["assignment_id"]), int(r["student_id"])))
            if sub is not None and sub["evaluation_status"] != "Returned for Revision":
                s_done += 1
                if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                    s_marks_obt += float(sub["marks"])
                    s_marks_pos += float(r["max_marks"])
        s_pct = round((s_done * 100.0) / len(s_alloc), 1) if s_alloc else 0.0
        s_avg_marks = round((s_marks_obt * 100.0) / s_marks_pos, 1) if s_marks_pos > 0 else None
        subject_overview.append(
            {
                "id": sid,
                "name": subj["name"],
                "code": subj["code"],
                "color": subj["color"],
                "enrolled_count": int(subj["enrolled_count"] or 0),
                "assignment_count": int(subj["assignment_count"] or 0),
                "completion_pct": s_pct,
                "avg_marks_pct": s_avg_marks,
                "submitted": s_done,
                "total_allocations": len(s_alloc),
            }
        )

    # Students requiring attention — computed via O(1) batch aggregation (no N+1!)
    summary_map = get_all_student_official_summaries(
        db, recipient_rows=recipient_rows, latest_map=latest_map, ref_now=ref_now
    )
    students_rows = db.execute(
        "SELECT id, name, usn, email, department, semester, section FROM users WHERE role = 'STUDENT' AND is_active = 1 ORDER BY LOWER(name) ASC"
    ).fetchall()
    attention_students = []
    for st in students_rows:
        sm = summary_map.get(int(st["id"]), _empty_student_summary())
        if sm["overdue"] > 0 or (sm["total_assigned"] > 0 and sm["completion_pct"] < 50):
            attention_students.append({**dict(st), **sm})
    attention_students.sort(key=lambda x: (-x["overdue"], x["completion_pct"], x["name"].lower()))

    recent_announcements = db.execute(
        """
        SELECT * FROM announcements
        WHERE status = 'Published'
        ORDER BY is_pinned DESC, created_at DESC, id DESC
        LIMIT 4
        """
    ).fetchall()

    # 8-week submission trend
    current_monday = ref_now.date() - timedelta(days=ref_now.date().weekday())
    weekly_trend = []
    bucket_idx: dict[str, int] = {}
    for offset in range(7, -1, -1):
        wk_start = current_monday - timedelta(weeks=offset)
        wk_iso = wk_start.isoformat()
        bucket_idx[wk_iso] = len(weekly_trend)
        weekly_trend.append(
            {"label": wk_start.strftime("%b %d"), "start": wk_iso, "submissions": 0, "late": 0}
        )

    all_subs = db.execute("SELECT submitted_at, is_late FROM submissions").fetchall()
    for sr in all_subs:
        raw_d = str(sr["submitted_at"] or "")[:10]
        try:
            sd = date.fromisoformat(raw_d)
        except ValueError:
            continue
        wk_start = (sd - timedelta(days=sd.weekday())).isoformat()
        idx = bucket_idx.get(wk_start)
        if idx is not None:
            weekly_trend[idx]["submissions"] += 1
            if sr["is_late"]:
                weekly_trend[idx]["late"] += 1

    max_weekly = max((w["submissions"] for w in weekly_trend), default=1) or 1
    pending_extensions_count = int(
        db.execute("SELECT COUNT(*) FROM extension_requests WHERE status = 'Pending'").fetchone()[0]
    )
    admin_row = db.execute("SELECT id FROM users WHERE role = 'ADMIN' LIMIT 1").fetchone()
    unread_mentor_messages_count = 0
    if admin_row is not None:
        unread_mentor_messages_count = int(
            db.execute(
                "SELECT COUNT(*) FROM direct_messages WHERE recipient_id = ? AND is_read = 0",
                (admin_row["id"],),
            ).fetchone()[0]
        )
    risk_leaderboard = build_risk_leaderboard(db, summary_map=summary_map)

    return {
        "cards": {
            "total_students": total_students,
            "active_students": active_students,
            "total_subjects": total_subjects,
            "total_assignments": total_assignments,
            "draft_assignments": draft_assignments,
            "pending_submissions": pending_submissions,
            "received_submissions": received_submissions,
            "overdue_submissions": overdue_submissions,
            "awaiting_evaluation": awaiting_evaluation,
            "avg_completion": avg_completion,
            "upcoming_deadlines": len(upcoming_deadlines),
            "on_time_pct": on_time_pct,
            "late_pct": late_pct,
            "avg_marks_pct": avg_marks_pct,
            "missing_submissions": overdue_submissions,
            "pending_extensions": pending_extensions_count,
            "unread_messages": unread_mentor_messages_count,
        },
        "upcoming_deadlines": upcoming_deadlines,
        "recent_submissions": recent_submissions,
        "subject_overview": subject_overview,
        "attention_students": attention_students[:6],
        "risk_leaderboard": risk_leaderboard[:10],
        "recent_announcements": recent_announcements,
        "weekly_trend": weekly_trend,
        "max_weekly": max_weekly,
    }


def build_student_official_analytics(db: sqlite3.Connection, student_id: int) -> dict[str, Any]:
    """Compute student-only official academic analytics (separate from personal budget)."""
    summary = get_student_official_summary(db, student_id)
    ref_now = now_ist()
    latest_map = get_latest_submission_map(db, student_id=student_id)

    enrolled_subjects = db.execute(
        """
        SELECT s.id, s.name, s.code, s.color
        FROM subject_enrollments se
        JOIN academic_subjects s ON s.id = se.subject_id
        WHERE se.student_id = ? AND se.status = 'Active' AND s.status = 'Active'
        ORDER BY LOWER(s.name) ASC
        """,
        (student_id,),
    ).fetchall()

    subject_breakdown = []
    for subj in enrolled_subjects:
        sid = int(subj["id"])
        asgs = db.execute(
            """
            SELECT oa.id, oa.max_marks
            FROM assignment_recipients ar
            JOIN official_assignments oa ON oa.id = ar.assignment_id
            WHERE ar.student_id = ? AND oa.subject_id = ? AND oa.status = 'Published'
            """,
            (student_id, sid),
        ).fetchall()
        done = 0
        obt = 0.0
        pos = 0.0
        for a in asgs:
            sub = latest_map.get((int(a["id"]), student_id))
            if sub is not None and sub["evaluation_status"] != "Returned for Revision":
                done += 1
                if sub["evaluation_status"] == "Evaluated" and sub["marks"] is not None:
                    obt += float(sub["marks"])
                    pos += float(a["max_marks"])
        pct = round((done * 100.0) / len(asgs), 1) if asgs else 0.0
        avg_m = round((obt * 100.0) / pos, 1) if pos > 0 else None
        subject_breakdown.append(
            {
                "id": sid,
                "name": subj["name"],
                "code": subj["code"],
                "color": subj["color"],
                "total": len(asgs),
                "submitted": done,
                "completion_pct": pct,
                "avg_marks_pct": avg_m,
            }
        )

    # 8-week student submission activity
    current_monday = ref_now.date() - timedelta(days=ref_now.date().weekday())
    weekly = []
    idx_map = {}
    for offset in range(7, -1, -1):
        wk = current_monday - timedelta(weeks=offset)
        idx_map[wk.isoformat()] = len(weekly)
        weekly.append({"label": wk.strftime("%b %d"), "count": 0})
    subs = db.execute("SELECT submitted_at FROM submissions WHERE student_id = ?", (student_id,)).fetchall()
    for sr in subs:
        try:
            sd = date.fromisoformat(str(sr["submitted_at"])[:10])
        except ValueError:
            continue
        wk = (sd - timedelta(days=sd.weekday())).isoformat()
        if wk in idx_map:
            weekly[idx_map[wk]]["count"] += 1
    max_wk = max((w["count"] for w in weekly), default=1) or 1

    # Evaluated marks over time (improvement trend)
    marks_trend = db.execute(
        """
        SELECT oa.title, oa.max_marks, sub.marks, sub.evaluated_at
        FROM submissions sub
        JOIN official_assignments oa ON oa.id = sub.assignment_id
        WHERE sub.student_id = ? AND sub.evaluation_status = 'Evaluated' AND sub.marks IS NOT NULL
        ORDER BY sub.evaluated_at ASC, sub.id ASC
        LIMIT 12
        """,
        (student_id,),
    ).fetchall()
    marks_points = [
        {
            "title": r["title"],
            "marks": float(r["marks"]),
            "max_marks": float(r["max_marks"]),
            "pct": round((float(r["marks"]) * 100.0) / float(r["max_marks"]), 1) if float(r["max_marks"]) > 0 else 0,
            "date": str(r["evaluated_at"] or "")[:10],
        }
        for r in marks_trend
    ]

    # Upcoming 7-day official workload
    upcoming_end = (ref_now.date() + timedelta(days=7)).isoformat()
    upcoming_workload = int(
        db.execute(
            """
            SELECT COALESCE(SUM(oa.estimated_minutes), 0)
            FROM assignment_recipients ar
            JOIN official_assignments oa ON oa.id = ar.assignment_id
            WHERE ar.student_id = ? AND oa.status = 'Published'
              AND oa.deadline_date >= ? AND oa.deadline_date <= ?
              AND ar.progress_status IN ('Assigned', 'In Progress', 'Returned for Revision')
            """,
            (student_id, ref_now.date().isoformat(), upcoming_end),
        ).fetchone()[0]
        or 0
    )

    return {
        "summary": summary,
        "subjects": subject_breakdown,
        "weekly": weekly,
        "max_weekly": max_wk,
        "marks_trend": marks_points,
        "upcoming_workload_minutes": upcoming_workload,
    }


# ---------------------------------------------------------------------------
# Personal Budget & Expense Tracker (Integer Paise — ZERO Floating-Point Math)
# ---------------------------------------------------------------------------

def parse_rupees_to_paise(raw_value: str) -> Tuple[Optional[str], int]:
    """Convert a rupee string like '250.50' cleanly to integer paise (25050)."""
    cleaned = (raw_value or "").strip().replace(",", "").replace("₹", "").strip()
    if not cleaned:
        return "Amount is required.", 0
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return "Enter a valid amount in Rupees (e.g., 250 or 250.50).", 0
    if dec < 0:
        return "Amount cannot be negative.", 0
    if dec > Decimal("10000000"):
        return "Amount exceeds the allowed maximum.", 0
    paise = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return None, paise


def format_inr(paise: int) -> str:
    """Format integer paise as Indian Rupees string (e.g., ₹1,234.50)."""
    sign = "-" if paise < 0 else ""
    abs_p = abs(int(paise))
    rupees, rem = divmod(abs_p, 100)
    s = str(rupees)
    # Indian numbering grouping (last 3 digits, then pairs of 2)
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        formatted = ",".join(groups) + "," + last3
    else:
        formatted = s
    if rem == 0:
        return f"{sign}₹{formatted}"
    return f"{sign}₹{formatted}.{rem:02d}"


def paise_to_input(paise: int) -> str:
    rupees, rem = divmod(max(0, int(paise)), 100)
    return f"{rupees}.{rem:02d}" if rem else str(rupees)


def build_budget_summary(
    db: sqlite3.Connection,
    user_id: int,
    year_month: str,
    tx_type_filter: str = "",
    category_filter: str = "",
    search_query: str = "",
    date_filter: str = "",
) -> dict[str, Any]:
    """Build monthly budget summary & insights using exact integer paise."""
    year, month = int(year_month[:4]), int(year_month[5:7])
    days_in_month = calendar.monthrange(year, month)[1]
    start_date = f"{year:04d}-{month:02d}-01"
    end_date = f"{year:04d}-{month:02d}-{days_in_month:02d}"

    budget_row = db.execute(
        "SELECT budget_paise FROM monthly_budgets WHERE user_id = ? AND year_month = ?",
        (user_id, year_month),
    ).fetchone()
    monthly_budget_paise = int(budget_row["budget_paise"]) if budget_row else 0

    month_tx = db.execute(
        """
        SELECT * FROM financial_transactions
        WHERE user_id = ? AND tx_date >= ? AND tx_date <= ?
        ORDER BY tx_date DESC, id DESC
        """,
        (user_id, start_date, end_date),
    ).fetchall()

    total_income_paise = sum(int(t["amount_paise"]) for t in month_tx if t["tx_type"] == "income")
    total_expense_paise = sum(int(t["amount_paise"]) for t in month_tx if t["tx_type"] == "expense")
    net_balance_paise = total_income_paise - total_expense_paise
    remaining_budget_paise = monthly_budget_paise - total_expense_paise

    today = today_ist()
    if today.year == year and today.month == month:
        elapsed_days = max(1, today.day)
        remaining_days = max(1, days_in_month - today.day + 1)
    elif (year, month) < (today.year, today.month):
        elapsed_days = days_in_month
        remaining_days = 0
    else:
        elapsed_days = 1
        remaining_days = days_in_month

    avg_daily_spend_paise = total_expense_paise // elapsed_days
    daily_allowance_paise = (
        max(0, remaining_budget_paise) // remaining_days
        if remaining_days > 0 and monthly_budget_paise > 0
        else 0
    )
    utilization_pct = (
        round((total_expense_paise * 100.0) / monthly_budget_paise, 1)
        if monthly_budget_paise > 0
        else 0.0
    )
    is_overspent = monthly_budget_paise > 0 and total_expense_paise > monthly_budget_paise

    cat_totals: dict[str, int] = {}
    for t in month_tx:
        if t["tx_type"] == "expense":
            cat_totals[t["category"]] = cat_totals.get(t["category"], 0) + int(t["amount_paise"])
    category_breakdown = sorted(
        [
            {
                "category": cat,
                "paise": amt,
                "label": format_inr(amt),
                "pct": round((amt * 100.0) / total_expense_paise, 1) if total_expense_paise > 0 else 0.0,
            }
            for cat, amt in cat_totals.items()
        ],
        key=lambda x: -x["paise"],
    )
    highest_category = category_breakdown[0] if category_breakdown else None

    # Apply transaction table filters (KPI cards always reflect the full month)
    filtered = []
    q_low = (search_query or "").strip().lower()
    for t in month_tx:
        if tx_type_filter in ("income", "expense") and t["tx_type"] != tx_type_filter:
            continue
        if category_filter and t["category"] != category_filter:
            continue
        if date_filter and t["tx_date"] != date_filter:
            continue
        if q_low and q_low not in (t["category"] + " " + (t["note"] or "")).lower():
            continue
        filtered.append(
            {
                **dict(t),
                "amount_label": format_inr(int(t["amount_paise"])),
                "amount_input": paise_to_input(int(t["amount_paise"])),
            }
        )

    # Distinct months with activity/budget for history selector
    hist_months = {
        r[0]
        for r in db.execute(
            "SELECT DISTINCT SUBSTR(tx_date, 1, 7) FROM financial_transactions WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    }
    hist_months.update(
        r[0]
        for r in db.execute(
            "SELECT DISTINCT year_month FROM monthly_budgets WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    )
    hist_months.add(today.strftime("%Y-%m"))
    hist_months.add(year_month)

    prev_y, prev_m = (year, month - 1) if month > 1 else (year - 1, 12)
    next_y, next_m = (year, month + 1) if month < 12 else (year + 1, 1)

    return {
        "year_month": year_month,
        "month_label": f"{calendar.month_name[month]} {year}",
        "prev_month": f"{prev_y:04d}-{prev_m:02d}",
        "next_month": f"{next_y:04d}-{next_m:02d}",
        "available_months": sorted(hist_months, reverse=True),
        "monthly_budget_paise": monthly_budget_paise,
        "monthly_budget_label": format_inr(monthly_budget_paise),
        "monthly_budget_input": paise_to_input(monthly_budget_paise),
        "total_income_paise": total_income_paise,
        "total_income_label": format_inr(total_income_paise),
        "total_expense_paise": total_expense_paise,
        "total_expense_label": format_inr(total_expense_paise),
        "net_balance_paise": net_balance_paise,
        "net_balance_label": format_inr(net_balance_paise),
        "remaining_budget_paise": remaining_budget_paise,
        "remaining_budget_label": format_inr(remaining_budget_paise),
        "avg_daily_spend_label": format_inr(avg_daily_spend_paise),
        "daily_allowance_label": format_inr(daily_allowance_paise),
        "utilization_pct": utilization_pct,
        "utilization_bar_pct": min(100, round(utilization_pct)),
        "is_overspent": is_overspent,
        "highest_category": highest_category,
        "category_breakdown": category_breakdown,
        "transactions": filtered,
        "remaining_days": remaining_days,
    }
