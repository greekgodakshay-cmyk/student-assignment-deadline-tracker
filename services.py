"""Domain services for recommendations, notifications, analytics, workload,
calendar generation, recurring assignments, and activity logging.

All logic is deterministic, 100% local, and easy to follow during a viva.
"""

import calendar
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from werkzeug.utils import secure_filename

PRIORITY_WEIGHT = {"High": 30, "Medium": 18, "Low": 8}
RECURRENCE_FREQUENCIES = ("daily", "weekly", "monthly")
RECURRENCE_HORIZON_DAYS = 30
NOTIFICATION_UPCOMING_DAYS = 3
ALLOWED_FOCUS_MODES = ("focus", "short_break", "long_break")


def format_duration(minutes: Optional[int]) -> str:
    """Format a duration in minutes into a compact human-readable label."""
    total = max(0, int(minutes or 0))
    hours, rem = divmod(total, 60)
    if hours and rem:
        return f"{hours}h {rem}m"
    if hours:
        return f"{hours}h"
    return f"{rem}m"


def format_file_size(num_bytes: int) -> str:
    """Format byte counts as B, KB, or MB."""
    size = max(0, int(num_bytes or 0))
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def is_allowed_filename(filename: str, allowed_extensions: frozenset[str]) -> bool:
    """Validate that a filename has an allowed extension and no empty stem."""
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in allowed_extensions


def safe_original_filename(raw_name: str) -> str:
    """Sanitize a user-supplied filename for display and safe downloads."""
    cleaned = secure_filename(Path(raw_name or "attachment").name)
    return cleaned[:180] if cleaned else "attachment"


def log_activity(
    db: sqlite3.Connection,
    user_id: int,
    action: str,
    entity_type: str,
    description: str,
    entity_id: Optional[int] = None,
) -> None:
    """Record a user-scoped audit trail entry."""
    db.execute(
        """
        INSERT INTO activity_logs (user_id, action, entity_type, entity_id, description)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, action, entity_type, entity_id, description[:300]),
    )


def score_assignment(
    row: dict[str, Any] | sqlite3.Row,
    today: Optional[date] = None,
) -> tuple[int, str]:
    """Compute a deterministic urgency/priority score (higher = do sooner).

    Factors:
      1. Deadline proximity (up to 65 pts; overdue items scale higher)
      2. Priority level (High=30, Medium=18, Low=8)
      3. Estimated workload (0..15 pts, rewarding starting larger tasks early)
      4. Status continuity bonus (+6 pts for 'In Progress')
    Returns (score, concise explanation).
    """
    if today is None:
        today = date.today()

    status = row["status"]
    if status == "Completed":
        return 0, "Completed"

    due = date.fromisoformat(row["due_date"])
    days_left = (due - today).days
    priority = row["priority"]
    estimated_minutes = int(row["estimated_minutes"] or 0)

    # 1. Deadline proximity score
    reasons: list[str] = []
    if days_left < 0:
        overdue_days = abs(days_left)
        deadline_score = min(65, 50 + overdue_days * 3)
        reasons.append(f"Overdue by {overdue_days}d")
    elif days_left == 0:
        deadline_score = 48
        reasons.append("Due today")
    elif days_left == 1:
        deadline_score = 42
        reasons.append("Due tomorrow")
    elif days_left <= 3:
        deadline_score = 34 - (days_left - 2) * 3
        reasons.append(f"Due in {days_left}d")
    elif days_left <= 7:
        deadline_score = max(16, 26 - (days_left - 4) * 3)
        reasons.append(f"Due in {days_left}d")
    elif days_left <= 14:
        deadline_score = max(8, 14 - (days_left - 8))
        reasons.append(f"Due in {days_left}d")
    else:
        deadline_score = 4
        reasons.append(f"Due in {days_left}d")

    # 2. Priority score
    priority_score = PRIORITY_WEIGHT.get(priority, 10)
    if priority == "High":
        reasons.append("High priority")
    elif priority == "Medium":
        reasons.append("Medium priority")
    else:
        reasons.append("Low priority")

    # 3. Workload score (larger pending effort needs earlier start)
    if estimated_minutes >= 240:
        workload_score = 15
    elif estimated_minutes >= 120:
        workload_score = 10
    elif estimated_minutes >= 60:
        workload_score = 6
    elif estimated_minutes > 0:
        workload_score = 3
    else:
        workload_score = 0

    if estimated_minutes > 0:
        reasons.append(f"~{format_duration(estimated_minutes)} effort")

    # 4. Continuity bonus
    status_score = 6 if status == "In Progress" else 0
    if status == "In Progress":
        reasons.append("Already in progress")

    total = deadline_score + priority_score + workload_score + status_score
    return total, " • ".join(reasons)


def rank_recommendations(
    rows: list[sqlite3.Row],
    today: Optional[date] = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Return top incomplete assignments ranked by deterministic urgency score."""
    if today is None:
        today = date.today()

    ranked: list[dict[str, Any]] = []
    for row in rows:
        if row["status"] == "Completed":
            continue
        score, reason = score_assignment(row, today)
        due = date.fromisoformat(row["due_date"])
        days_left = (due - today).days
        ranked.append(
            {
                "id": row["id"],
                "title": row["title"],
                "subject_name": row["subject_name"],
                "subject_code": row["subject_code"],
                "due_date": row["due_date"],
                "days_left": days_left,
                "priority": row["priority"],
                "status": row["status"],
                "estimated_minutes": int(row["estimated_minutes"] or 0),
                "estimated_label": format_duration(row["estimated_minutes"]),
                "score": score,
                "reason": reason,
                "is_overdue": days_left < 0,
            }
        )

    ranked.sort(
        key=lambda item: (
            -item["score"],
            item["due_date"],
            item["id"],
        )
    )
    return ranked[:limit] if limit > 0 else ranked


def get_assignment_stats(
    db: sqlite3.Connection,
    user_id: int,
    today_str: Optional[str] = None,
) -> sqlite3.Row:
    """Compute dashboard/list summary counts using the exact same subject join and filter rules as /assignments."""
    if today_str is None:
        today_str = date.today().isoformat()
    return db.execute(
        """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN a.status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
            COALESCE(SUM(CASE WHEN a.status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
            COALESCE(SUM(CASE WHEN a.status = 'Completed' THEN 1 ELSE 0 END), 0) AS completed,
            COALESCE(SUM(CASE WHEN a.due_date < ? AND a.status != 'Completed' THEN 1 ELSE 0 END), 0) AS overdue
        FROM assignments a
        JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
        WHERE a.user_id = ?
        """,
        (today_str, user_id),
    ).fetchone()


def build_radar_data(
    active_rows: list[sqlite3.Row],
    stats: dict[str, int] | sqlite3.Row,
    today: Optional[date] = None,
    limit: int = 12,
) -> dict[str, Any]:
    """Build concise, real-data summary and orbit nodes for the dashboard Academic Radar."""
    if today is None:
        today = date.today()

    total = int(stats["total"] or 0)
    pending = int(stats["pending"] or 0)
    in_progress = int(stats["in_progress"] or 0)
    completed = int(stats["completed"] or 0)
    overdue = int(stats["overdue"] or 0)

    scored: list[tuple[int, str, dict[str, Any]]] = []
    due_soon_count = 0
    for row in active_rows:
        if row["status"] == "Completed":
            continue
        due = date.fromisoformat(row["due_date"])
        days_left = (due - today).days
        if days_left < 0:
            state = "overdue"
            due_label = f"{abs(days_left)}d overdue"
        elif days_left == 0:
            state = "due_today"
            due_label = "Due today"
            due_soon_count += 1
        elif days_left == 1:
            state = "soon"
            due_label = "Due tomorrow"
            due_soon_count += 1
        elif days_left <= 7:
            state = "soon"
            due_label = f"Due in {days_left}d"
            due_soon_count += 1
        else:
            state = "later"
            due_label = f"Due in {days_left}d"

        urgency, _ = score_assignment(row, today=today)
        scored.append(
            (
                -urgency,
                row["due_date"],
                {
                    "id": row["id"],
                    "title": row["title"],
                    "subject": row["subject_name"],
                    "due_date": row["due_date"],
                    "days_left": days_left,
                    "due_label": due_label,
                    "priority": row["priority"],
                    "status": row["status"],
                    "state": state,
                    "estimated_label": format_duration(row["estimated_minutes"]),
                },
            )
        )

    scored.sort(key=lambda item: (item[0], item[1], item[2]["id"]))
    nodes = [item[2] for item in scored[:limit]]

    if total == 0:
        status_text = "No assignments yet"
    elif not scored:
        status_text = "All caught up"
    else:
        parts: list[str] = []
        if overdue > 0:
            parts.append(f"{overdue} overdue")
        if due_soon_count > 0:
            parts.append(f"{due_soon_count} due soon")
        if not parts:
            parts.append(f"{len(scored)} active")
        status_text = " \u00b7 ".join(parts)

    return {
        "summary": {
            "total": total,
            "pending": pending,
            "in_progress": in_progress,
            "completed": completed,
            "overdue": overdue,
            "due_soon": due_soon_count,
            "active": len(scored),
        },
        "status_text": status_text,
        "nodes": nodes,
    }


def advance_date(current: date, frequency: str, interval_value: int = 1) -> date:
    """Advance a date by daily, weekly, or monthly recurrence with month-end clamping."""
    step = max(1, int(interval_value or 1))
    if frequency == "daily":
        return current + timedelta(days=step)
    if frequency == "weekly":
        return current + timedelta(weeks=step)
    if frequency == "monthly":
        month_index = (current.month - 1) + step
        new_year = current.year + month_index // 12
        new_month = (month_index % 12) + 1
        last_day = calendar.monthrange(new_year, new_month)[1]
        return date(new_year, new_month, min(current.day, last_day))
    raise ValueError(f"Unsupported recurrence frequency: {frequency}")


def sync_recurring_assignments(
    db: sqlite3.Connection,
    user_id: int,
    today: Optional[date] = None,
    horizon_days: int = RECURRENCE_HORIZON_DAYS,
) -> int:
    """Generate due assignment instances from active recurring rules without duplicates."""
    if today is None:
        today = date.today()
    horizon = today + timedelta(days=horizon_days)

    rules = db.execute(
        """
        SELECT * FROM recurring_rules
        WHERE user_id = ? AND is_active = 1
        ORDER BY id ASC
        """,
        (user_id,),
    ).fetchall()

    created_count = 0
    for rule in rules:
        next_due = date.fromisoformat(rule["next_due_date"])
        end_date = date.fromisoformat(rule["end_date"]) if rule["end_date"] else None
        advanced = False
        guard = 0

        while next_due <= horizon and guard < 60:
            guard += 1
            if end_date is not None and next_due > end_date:
                break

            due_str = next_due.isoformat()
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO assignments
                    (user_id, subject_id, title, description, due_date, priority, status,
                     estimated_minutes, recurring_rule_id)
                VALUES (?, ?, ?, ?, ?, ?, 'Pending', ?, ?)
                """,
                (
                    user_id,
                    rule["subject_id"],
                    rule["title"],
                    rule["description"],
                    due_str,
                    rule["priority"],
                    rule["estimated_minutes"],
                    rule["id"],
                ),
            )
            if cursor.rowcount > 0:
                created_count += 1
                log_activity(
                    db,
                    user_id,
                    "recurring_generated",
                    "assignment",
                    f"Auto-created recurring assignment '{rule['title']}' due {due_str}.",
                    cursor.lastrowid,
                )

            next_due = advance_date(next_due, rule["frequency"], rule["interval_value"])
            advanced = True

        if advanced:
            still_active = 1 if (end_date is None or next_due <= end_date) else 0
            db.execute(
                """
                UPDATE recurring_rules
                SET next_due_date = ?, is_active = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                """,
                (next_due.isoformat(), still_active, rule["id"], user_id),
            )

    if created_count > 0:
        db.commit()
    return created_count


def sync_notifications(
    db: sqlite3.Connection,
    user_id: int,
    today: Optional[date] = None,
) -> int:
    """Create deduplicated overdue, due-today, and upcoming deadline notifications."""
    if today is None:
        today = date.today()
    today_str = today.isoformat()
    upcoming_end = (today + timedelta(days=NOTIFICATION_UPCOMING_DAYS)).isoformat()

    rows = db.execute(
        """
        SELECT a.id, a.title, a.due_date, a.priority, s.subject_name
        FROM assignments a
        JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
        WHERE a.user_id = ?
          AND a.status != 'Completed'
          AND a.due_date <= ?
        ORDER BY a.due_date ASC, a.id ASC
        """,
        (user_id, upcoming_end),
    ).fetchall()

    # Remove stale deadline alerts for assignments that are already Completed.
    db.execute(
        """
        DELETE FROM notifications
        WHERE user_id = ?
          AND assignment_id IN (
              SELECT id FROM assignments WHERE user_id = ? AND status = 'Completed'
          )
        """,
        (user_id, user_id),
    )

    created = 0
    for row in rows:
        due = date.fromisoformat(row["due_date"])
        days_left = (due - today).days

        if days_left < 0:
            kind = "overdue"
            overdue_days = abs(days_left)
            title = f"Overdue: {row['title']}"
            message = (
                f"{row['subject_name']} assignment was due {row['due_date']} "
                f"({overdue_days} day{'s' if overdue_days != 1 else ''} overdue)."
            )
            dedupe_key = f"overdue:{row['id']}:{row['due_date']}:{today_str}"
        elif days_left == 0:
            kind = "due_today"
            title = f"Due today: {row['title']}"
            message = f"{row['subject_name']} ({row['priority']} priority) is due today ({row['due_date']})."
            dedupe_key = f"due_today:{row['id']}:{row['due_date']}"
        else:
            kind = "upcoming"
            title = f"Upcoming: {row['title']}"
            message = (
                f"{row['subject_name']} is due on {row['due_date']} "
                f"({days_left} day{'s' if days_left != 1 else ''} remaining)."
            )
            dedupe_key = f"upcoming:{row['id']}:{row['due_date']}"

        cursor = db.execute(
            """
            INSERT OR IGNORE INTO notifications
                (user_id, assignment_id, kind, title, message, dedupe_key)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, row["id"], kind, title[:180], message[:300], dedupe_key),
        )
        if cursor.rowcount > 0:
            created += 1

    db.commit()
    return created


def build_calendar_month(
    assignments: list[sqlite3.Row],
    year: int,
    month: int,
    today: Optional[date] = None,
) -> dict[str, Any]:
    """Build a Sunday-first monthly calendar grid populated with assignment deadlines."""
    if today is None:
        today = date.today()
    today_str = today.isoformat()

    by_date: dict[str, list[dict[str, Any]]] = {}
    for row in assignments:
        due_str = row["due_date"]
        is_overdue = due_str < today_str and row["status"] != "Completed"
        if row["status"] == "Completed":
            tone = "completed"
        elif is_overdue:
            tone = "overdue"
        elif row["status"] == "In Progress":
            tone = "in-progress"
        else:
            tone = "pending"

        by_date.setdefault(due_str, []).append(
            {
                "id": row["id"],
                "title": row["title"],
                "subject_name": row["subject_name"],
                "subject_code": row["subject_code"],
                "due_date": due_str,
                "priority": row["priority"],
                "status": row["status"],
                "is_overdue": is_overdue,
                "tone": tone,
            }
        )

    cal = calendar.Calendar(firstweekday=6)  # Sunday start
    weeks: list[list[dict[str, Any]]] = []
    for week in cal.monthdatescalendar(year, month):
        week_cells = []
        for day_obj in week:
            iso = day_obj.isoformat()
            week_cells.append(
                {
                    "date": iso,
                    "day": day_obj.day,
                    "in_month": day_obj.month == month,
                    "is_today": day_obj == today,
                    "entries": by_date.get(iso, []),
                }
            )
        weeks.append(week_cells)

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    return {
        "year": year,
        "month": month,
        "month_name": calendar.month_name[month],
        "weeks": weeks,
        "prev_year": prev_year,
        "prev_month": prev_month,
        "next_year": next_year,
        "next_month": next_month,
        "month_total": sum(
            len(items)
            for d, items in by_date.items()
            if d.startswith(f"{year:04d}-{month:02d}-")
        ),
    }


def _parse_iso_datetime(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    raw = str(value).strip().split(" ")[0].split("T")[0]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def build_analytics(
    db: sqlite3.Connection,
    user_id: int,
    today: Optional[date] = None,
) -> dict[str, Any]:
    """Compute overall, subject-wise, priority, and 8-week productivity analytics."""
    if today is None:
        today = date.today()
    today_str = today.isoformat()

    stats = db.execute(
        """
        SELECT
            COUNT(*) AS total,
            COALESCE(SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
            COALESCE(SUM(CASE WHEN status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
            COALESCE(SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END), 0) AS completed,
            COALESCE(SUM(CASE WHEN due_date < ? AND status != 'Completed' THEN 1 ELSE 0 END), 0) AS overdue,
            COALESCE(SUM(CASE WHEN status != 'Completed' THEN estimated_minutes ELSE 0 END), 0) AS remaining_minutes
        FROM assignments
        WHERE user_id = ?
        """,
        (today_str, user_id),
    ).fetchone()

    total = int(stats["total"] or 0)
    completed = int(stats["completed"] or 0)
    completion_pct = round((completed * 100) / total) if total > 0 else 0

    subject_rows = db.execute(
        """
        SELECT
            s.id,
            s.subject_name,
            s.subject_code,
            COUNT(a.id) AS total,
            COALESCE(SUM(CASE WHEN a.status = 'Completed' THEN 1 ELSE 0 END), 0) AS completed,
            COALESCE(SUM(CASE WHEN a.status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
            COALESCE(SUM(CASE WHEN a.status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
            COALESCE(SUM(CASE WHEN a.due_date < ? AND a.status != 'Completed' THEN 1 ELSE 0 END), 0) AS overdue
        FROM subjects s
        LEFT JOIN assignments a ON a.subject_id = s.id AND a.user_id = s.user_id
        WHERE s.user_id = ?
        GROUP BY s.id
        ORDER BY LOWER(s.subject_name) ASC, s.id ASC
        """,
        (today_str, user_id),
    ).fetchall()

    subjects_data = []
    for row in subject_rows:
        s_total = int(row["total"] or 0)
        s_done = int(row["completed"] or 0)
        s_pct = round((s_done * 100) / s_total) if s_total > 0 else 0
        subjects_data.append(
            {
                "id": row["id"],
                "subject_name": row["subject_name"],
                "subject_code": row["subject_code"],
                "total": s_total,
                "completed": s_done,
                "in_progress": int(row["in_progress"] or 0),
                "pending": int(row["pending"] or 0),
                "overdue": int(row["overdue"] or 0),
                "completion_pct": s_pct,
            }
        )

    priority_rows = db.execute(
        """
        SELECT priority, COUNT(*) AS cnt
        FROM assignments
        WHERE user_id = ?
        GROUP BY priority
        """,
        (user_id,),
    ).fetchall()
    priority_map = {"High": 0, "Medium": 0, "Low": 0}
    for row in priority_rows:
        if row["priority"] in priority_map:
            priority_map[row["priority"]] = int(row["cnt"])

    # Weekly productivity trend (last 8 calendar weeks ending this week)
    current_week_start = today - timedelta(days=today.weekday())  # Monday
    week_buckets: list[dict[str, Any]] = []
    bucket_index: dict[date, int] = {}
    for offset in range(7, -1, -1):
        start = current_week_start - timedelta(weeks=offset)
        end = start + timedelta(days=6)
        bucket_index[start] = len(week_buckets)
        week_buckets.append(
            {
                "label": start.strftime("%b %d"),
                "start": start.isoformat(),
                "end": end.isoformat(),
                "completed": 0,
                "focus_minutes": 0,
            }
        )

    completed_rows = db.execute(
        """
        SELECT COALESCE(completed_at, updated_at) AS done_at
        FROM assignments
        WHERE user_id = ? AND status = 'Completed'
        """,
        (user_id,),
    ).fetchall()
    for row in completed_rows:
        done_date = _parse_iso_datetime(row["done_at"])
        if done_date is None:
            continue
        week_start = done_date - timedelta(days=done_date.weekday())
        idx = bucket_index.get(week_start)
        if idx is not None:
            week_buckets[idx]["completed"] += 1

    focus_rows = db.execute(
        """
        SELECT duration_minutes, completed_at
        FROM focus_sessions
        WHERE user_id = ? AND mode = 'focus'
        """,
        (user_id,),
    ).fetchall()
    total_focus_minutes = 0
    total_focus_sessions = len(focus_rows)
    for row in focus_rows:
        mins = int(row["duration_minutes"] or 0)
        total_focus_minutes += mins
        s_date = _parse_iso_datetime(row["completed_at"])
        if s_date is None:
            continue
        week_start = s_date - timedelta(days=s_date.weekday())
        idx = bucket_index.get(week_start)
        if idx is not None:
            week_buckets[idx]["focus_minutes"] += mins

    max_weekly_completed = max((w["completed"] for w in week_buckets), default=1)
    if max_weekly_completed == 0:
        max_weekly_completed = 1

    return {
        "stats": {
            "total": total,
            "pending": int(stats["pending"] or 0),
            "in_progress": int(stats["in_progress"] or 0),
            "completed": completed,
            "overdue": int(stats["overdue"] or 0),
            "completion_pct": completion_pct,
            "remaining_minutes": int(stats["remaining_minutes"] or 0),
            "remaining_label": format_duration(stats["remaining_minutes"]),
            "focus_minutes": total_focus_minutes,
            "focus_label": format_duration(total_focus_minutes),
            "focus_sessions": total_focus_sessions,
        },
        "subjects": subjects_data,
        "priorities": priority_map,
        "weekly": week_buckets,
        "max_weekly_completed": max_weekly_completed,
    }


def build_workload(
    rows: list[sqlite3.Row],
    daily_limit_minutes: int = 240,
    today: Optional[date] = None,
    days_ahead: int = 14,
) -> dict[str, Any]:
    """Calculate daily and weekly pending workload and flag overloaded days."""
    if today is None:
        today = date.today()
    limit_mins = max(60, min(960, int(daily_limit_minutes or 240)))

    daily_map: dict[str, dict[str, Any]] = {}
    for i in range(days_ahead):
        d = today + timedelta(days=i)
        iso = d.isoformat()
        daily_map[iso] = {
            "date": iso,
            "day_short": d.strftime("%a"),
            "label": d.strftime("%b %d"),
            "minutes": 0,
            "count": 0,
            "items": [],
            "overloaded": False,
            "pct_of_limit": 0,
        }

    overdue_minutes = 0
    overdue_count = 0
    this_week_minutes = 0
    next_week_minutes = 0
    later_minutes = 0
    today_str = today.isoformat()
    week1_end = (today + timedelta(days=6)).isoformat()
    week2_end = (today + timedelta(days=13)).isoformat()

    for row in rows:
        if row["status"] == "Completed":
            continue
        mins = int(row["estimated_minutes"] or 0)
        due = row["due_date"]
        if due < today_str:
            overdue_minutes += mins
            overdue_count += 1
        elif due <= week1_end:
            this_week_minutes += mins
        elif due <= week2_end:
            next_week_minutes += mins
        else:
            later_minutes += mins

        if due in daily_map:
            bucket = daily_map[due]
            bucket["minutes"] += mins
            bucket["count"] += 1
            bucket["items"].append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "subject_name": row["subject_name"],
                    "priority": row["priority"],
                    "estimated_minutes": mins,
                    "estimated_label": format_duration(mins),
                }
            )

    daily_list = list(daily_map.values())
    max_day_minutes = max(limit_mins, max((d["minutes"] for d in daily_list), default=limit_mins))
    overloaded_days = []
    for d in daily_list:
        d["overloaded"] = d["minutes"] > limit_mins
        d["hours_label"] = format_duration(d["minutes"])
        d["bar_pct"] = round((d["minutes"] * 100) / max_day_minutes) if max_day_minutes > 0 else 0
        if d["overloaded"]:
            overloaded_days.append(d)

    suggested = rank_recommendations(rows, today=today, limit=8)

    return {
        "daily_limit_minutes": limit_mins,
        "daily_limit_label": format_duration(limit_mins),
        "daily": daily_list,
        "max_day_minutes": max_day_minutes,
        "overloaded_days": overloaded_days,
        "overdue_minutes": overdue_minutes,
        "overdue_label": format_duration(overdue_minutes),
        "overdue_count": overdue_count,
        "this_week_minutes": this_week_minutes,
        "this_week_label": format_duration(this_week_minutes),
        "next_week_minutes": next_week_minutes,
        "next_week_label": format_duration(next_week_minutes),
        "later_minutes": later_minutes,
        "later_label": format_duration(later_minutes),
        "suggested_order": suggested,
    }
