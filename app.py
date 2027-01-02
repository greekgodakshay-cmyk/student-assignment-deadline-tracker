import hmac
import mimetypes
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional

from flask import (
    Flask,
    Response,
    abort,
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

import database
from blueprints.admin import admin_bp
from blueprints.budget import budget_bp
from blueprints.student_v2 import student_v2_bp
from config import Config
from pdf_report import generate_assignment_report_pdf
from security import (
    apply_security_headers,
    check_password_strength,
    escape_like,
    hash_password,
    normalize_email,
    rate_limiter,
    session_fingerprint,
    validate_registration_email,
    verify_password,
)
from services import (
    ALLOWED_FOCUS_MODES,
    RECURRENCE_FREQUENCIES,
    build_analytics,
    build_calendar_month,
    build_radar_data,
    build_workload,
    format_duration,
    format_file_size,
    get_assignment_stats,
    is_allowed_filename,
    log_activity,
    rank_recommendations,
    safe_original_filename,
    score_assignment,
    sync_notifications,
    sync_recurring_assignments,
)
from time_utils import format_ist_display, now_ist_iso, today_ist
from v2_services import build_mentor_dashboard_data, get_student_official_summary, log_audit
from v3_services import get_system_settings

ALLOWED_PRIORITIES = ("Low", "Medium", "High")
ALLOWED_STATUSES = ("Pending", "In Progress", "Completed")
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

SORT_OPTIONS = {
    "due_asc": (
        "a.due_date ASC, "
        "CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC, "
        "a.id ASC"
    ),
    "urgency": (
        "CASE a.status WHEN 'Completed' THEN 1 ELSE 0 END ASC, "
        "a.due_date ASC, "
        "CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC, "
        "a.id ASC"
    ),
    "priority": (
        "CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC, "
        "a.due_date ASC, a.id ASC"
    ),
    "status": (
        "CASE a.status WHEN 'Pending' THEN 1 WHEN 'In Progress' THEN 2 ELSE 3 END ASC, "
        "a.due_date ASC, a.id ASC"
    ),
    "newest": "a.created_at DESC, a.id DESC",
    "created_asc": "a.created_at ASC, a.id ASC",
}


def _escape_like(value: str) -> str:
    """Escape LIKE wildcard characters so %, _ and \\ are matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def create_app(test_config: Optional[dict[str, Any]] = None) -> Flask:
    """Create and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config is not None:
        app.config.from_mapping(test_config)

    database.init_app(app)

    # Lightweight thread-safe runtime metrics (in-process, zero external deps)
    _metrics_lock = threading.Lock()
    _started_at_monotonic = time.monotonic()
    _started_at_iso = now_ist_iso()
    _metrics: dict[str, Any] = {
        "total_requests": 0,
        "status_2xx": 0,
        "status_3xx": 0,
        "status_4xx": 0,
        "status_5xx": 0,
        "total_duration_ms": 0.0,
        "slow_requests": 0,
    }
    app.extensions["sat_metrics"] = {
        "lock": _metrics_lock,
        "data": _metrics,
        "started_at_monotonic": _started_at_monotonic,
        "started_at_iso": _started_at_iso,
    }

    # Register V2.0 modular blueprints
    app.register_blueprint(admin_bp)
    app.register_blueprint(student_v2_bp)
    app.register_blueprint(budget_bp)

    # Register concise Jinja template filters for display formatting
    app.jinja_env.filters["duration_label"] = format_duration
    app.jinja_env.filters["filesize_label"] = format_file_size
    app.jinja_env.filters["ist_datetime"] = format_ist_display

    def get_csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    @app.context_processor
    def inject_template_globals() -> dict[str, Any]:
        unread_count = 0
        unread_announcements = 0
        user = getattr(g, "user", None)
        is_admin_user = False
        is_student_user = False
        if user is not None:
            role = (user["role"] or "STUDENT").upper()
            is_admin_user = role == "ADMIN"
            is_student_user = role == "STUDENT"
            db = database.get_db()
            unread_count = int(
                db.execute(
                    "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = ? AND is_read = 0",
                    (user["id"],),
                ).fetchone()["cnt"]
            )
            if is_student_user:
                unread_announcements = int(
                    db.execute(
                        "SELECT COUNT(*) AS cnt FROM announcement_recipients WHERE user_id = ? AND is_read = 0",
                        (user["id"],),
                    ).fetchone()["cnt"]
                )

        db_ctx = database.get_db()
        sys_settings = get_system_settings(db_ctx)
        return {
            "csrf_token": get_csrf_token,
            "current_user": user,
            "is_admin_user": is_admin_user,
            "is_student_user": is_student_user,
            "today_iso": today_ist().isoformat(),
            "allowed_priorities": ALLOWED_PRIORITIES,
            "allowed_statuses": ALLOWED_STATUSES,
            "recurrence_frequencies": RECURRENCE_FREQUENCIES,
            "unread_notification_count": unread_count,
            "unread_announcement_count": unread_announcements,
            "auth_label": app.config["AUTH_LABEL"],
            "app_version": app.config.get("APP_VERSION", "3.0.0"),
            "system_settings": sys_settings,
        }

    @app.after_request
    def set_security_headers(response: Response) -> Response:
        req_id = getattr(g, "request_id", None)
        if req_id:
            response.headers["X-Request-ID"] = req_id
        started = getattr(g, "request_started_at", None)
        if started is not None and request.endpoint != "static":
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
            with _metrics_lock:
                _metrics["total_requests"] += 1
                _metrics["total_duration_ms"] += elapsed_ms
                if elapsed_ms >= 500.0:
                    _metrics["slow_requests"] += 1
                code = int(response.status_code)
                if 200 <= code < 300:
                    _metrics["status_2xx"] += 1
                elif 300 <= code < 400:
                    _metrics["status_3xx"] += 1
                elif 400 <= code < 500:
                    _metrics["status_4xx"] += 1
                elif code >= 500:
                    _metrics["status_5xx"] += 1

        is_sensitive = request.endpoint not in {"static", "healthz", "readyz"} and (
            getattr(g, "user", None) is not None
            or request.endpoint in {"login", "register"}
        )
        return apply_security_headers(response, is_sensitive=is_sensitive)

    @app.before_request
    def load_user_and_verify_csrf() -> Any:
        raw_rid = (request.headers.get("X-Request-ID") or "").strip()
        if raw_rid and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", raw_rid):
            g.request_id = raw_rid
        else:
            g.request_id = uuid.uuid4().hex[:16]
        g.request_started_at = time.perf_counter()

        # Skip rate limiting & session work on fast liveness/readiness probes
        if request.endpoint in {"healthz", "readyz"}:
            g.user = None
            return None

        # Global traffic flood guard (skip static files and pytest runs)
        if (
            app.config.get("RATE_LIMIT_ENABLED", True)
            and not app.config.get("TESTING", False)
            and request.endpoint != "static"
        ):
            client_ip = request.remote_addr or "local"
            ok, retry_after = rate_limiter.allow(
                f"global:{client_ip}",
                int(app.config.get("GLOBAL_RATE_LIMIT_MAX", 240)),
                int(app.config.get("GLOBAL_RATE_LIMIT_WINDOW_SEC", 60)),
            )
            if not ok:
                resp = make_rate_limit_response(retry_after)
                return resp

        user_id = session.get("user_id")
        g.user = None
        if user_id is not None:
            now_ts = int(time.time())
            # Enforce session idle and absolute timeouts
            created_ts = int(session.get("_created_at") or now_ts)
            last_seen_ts = int(session.get("_last_seen") or now_ts)
            idle_max = int(app.config.get("SESSION_IDLE_TIMEOUT_MINUTES", 60)) * 60
            abs_max = int(app.config.get("SESSION_ABSOLUTE_TIMEOUT_HOURS", 12)) * 3600
            ua_fp = session.get("_ua_fp")
            current_fp = session_fingerprint(request.headers.get("User-Agent", ""))

            expired = (now_ts - last_seen_ts) > idle_max or (now_ts - created_ts) > abs_max
            ua_mismatch = bool(ua_fp and not app.config.get("TESTING", False) and not hmac.compare_digest(str(ua_fp), str(current_fp)))

            if expired or ua_mismatch:
                session.clear()
            else:
                db = database.get_db()
                user = db.execute(
                    """
                    SELECT id, name, email, role, is_active, usn, department,
                           semester, section, last_login_at, session_version, created_at
                    FROM users WHERE id = ?
                    """,
                    (user_id,),
                ).fetchone()
                sess_ver_raw = session.get("session_version")
                sess_ver = int(sess_ver_raw) if isinstance(sess_ver_raw, int) or (isinstance(sess_ver_raw, str) and sess_ver_raw.isdigit()) else 0
                if (
                    user is None
                    or int(user["is_active"]) != 1
                    or sess_ver <= 0
                    or sess_ver != int(user["session_version"])
                ):
                    session.clear()
                else:
                    g.user = user
                    # Refresh sliding idle timestamp at most once every 30s to minimize cookie churn
                    if (now_ts - last_seen_ts) >= 30:
                        session["_last_seen"] = now_ts
                    # Keep legacy recurring occurrences and deadline notifications fresh on student GETs
                    if (
                        request.method == "GET"
                        and (user["role"] or "STUDENT").upper() == "STUDENT"
                        and request.endpoint not in {"static", "download_attachment", "export_pdf_report", "notifications_preview", "recent_activity_json"}
                        and not (request.blueprint in {"budget", "admin"})
                    ):
                        sync_recurring_assignments(db, user["id"])
                        sync_notifications(db, user["id"])

        if request.method == "POST":
            session_token = session.get("_csrf_token")
            submitted_token = (
                request.form.get("csrf_token", "")
                or request.headers.get("X-CSRFToken", "")
            )
            if (
                not session_token
                or not submitted_token
                or not hmac.compare_digest(str(session_token), str(submitted_token))
            ):
                abort(400)

    def make_rate_limit_response(retry_after: int) -> Response:
        resp = Response(
            render_template(
                "500.html",
                error_title="429 — Too Many Requests",
                error_message=f"Rate limit exceeded to protect the server. Please wait {retry_after} seconds and try again.",
            ),
            status=429,
        )
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped_view(*args: Any, **kwargs: Any) -> Any:
            if g.user is None:
                if request.accept_mimetypes.best == "application/json" and not request.accept_mimetypes.accept_html:
                    return jsonify({"error": "Authentication required."}), 401
                flash(f"Please {app.config['AUTH_LABEL'].lower()} to continue.", "error")
                return redirect(url_for("login"))
            return view(*args, **kwargs)

        return wrapped_view

    def _get_user_subjects(user_id: int) -> list[sqlite3.Row]:
        db = database.get_db()
        return db.execute(
            """
            SELECT s.id, s.user_id, s.subject_name, s.subject_code, s.created_at,
                   COUNT(a.id) AS assignment_count
            FROM subjects s
            LEFT JOIN assignments a
                ON a.subject_id = s.id AND a.user_id = s.user_id
            WHERE s.user_id = ?
            GROUP BY s.id
            ORDER BY LOWER(s.subject_name) ASC, s.id ASC
            """,
            (user_id,),
        ).fetchall()

    def _get_owned_subject_or_404(subject_id: int, user_id: int) -> sqlite3.Row:
        db = database.get_db()
        subject = db.execute(
            "SELECT id, user_id, subject_name, subject_code, created_at "
            "FROM subjects WHERE id = ? AND user_id = ?",
            (subject_id, user_id),
        ).fetchone()
        if subject is None:
            abort(404)
        return subject

    def _get_owned_assignment_or_404(assignment_id: int, user_id: int) -> sqlite3.Row:
        db = database.get_db()
        assignment = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.id = ? AND a.user_id = ?
            """,
            (assignment_id, user_id),
        ).fetchone()
        if assignment is None:
            abort(404)
        return assignment

    def _get_owned_subtask_or_404(subtask_id: int, user_id: int) -> sqlite3.Row:
        db = database.get_db()
        row = db.execute(
            "SELECT * FROM subtasks WHERE id = ? AND user_id = ?",
            (subtask_id, user_id),
        ).fetchone()
        if row is None:
            abort(404)
        return row

    def _get_owned_attachment_or_404(attachment_id: int, user_id: int) -> sqlite3.Row:
        db = database.get_db()
        row = db.execute(
            "SELECT * FROM attachments WHERE id = ? AND user_id = ?",
            (attachment_id, user_id),
        ).fetchone()
        if row is None:
            abort(404)
        return row

    def _get_owned_rule_or_404(rule_id: int, user_id: int) -> sqlite3.Row:
        db = database.get_db()
        row = db.execute(
            """
            SELECT r.*, s.subject_name, s.subject_code
            FROM recurring_rules r
            JOIN subjects s ON s.id = r.subject_id AND s.user_id = r.user_id
            WHERE r.id = ? AND r.user_id = ?
            """,
            (rule_id, user_id),
        ).fetchone()
        if row is None:
            abort(404)
        return row

    def _safe_upload_path(stored_filename: str) -> Path:
        """Resolve an attachment path and ensure it stays inside UPLOAD_FOLDER."""
        upload_dir = Path(app.config["UPLOAD_FOLDER"]).resolve()
        upload_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(stored_filename).name
        target = (upload_dir / safe_name).resolve()
        if not target.is_relative_to(upload_dir) or target == upload_dir:
            abort(400)
        return target

    def _remove_file_if_exists(stored_filename: str) -> None:
        try:
            path = _safe_upload_path(stored_filename)
            if path.is_file():
                path.unlink()
        except OSError:
            pass

    def _parse_estimated_minutes(raw_value: str) -> tuple[Optional[str], int]:
        cleaned = (raw_value or "").strip()
        if not cleaned:
            return None, 60
        try:
            minutes = int(cleaned)
        except ValueError:
            return "Estimated time must be a whole number of minutes.", 60
        if minutes < 0 or minutes > 6000:
            return "Estimated time must be between 0 and 6,000 minutes.", 60
        return None, minutes

    def _validate_assignment_form(
        form_data: dict[str, str], user_id: int
    ) -> tuple[list[str], Optional[dict[str, Any]]]:
        errors: list[str] = []
        title = form_data["title"]
        description = form_data["description"]
        subject_id_raw = form_data["subject_id"]
        due_date_raw = form_data["due_date"]
        priority = form_data["priority"]
        status = form_data["status"]
        est_error, estimated_minutes = _parse_estimated_minutes(
            form_data.get("estimated_minutes", "")
        )

        if not title:
            errors.append("Assignment title is required.")
        elif len(title) > 150:
            errors.append("Assignment title must be at most 150 characters.")

        if len(description) > 2000:
            errors.append("Description must be at most 2,000 characters.")

        parsed_subject_id: Optional[int] = None
        if not subject_id_raw:
            errors.append("Please select a subject.")
        else:
            try:
                parsed_subject_id = int(subject_id_raw)
            except ValueError:
                errors.append("Selected subject is invalid.")

        if parsed_subject_id is not None:
            db = database.get_db()
            subject_row = db.execute(
                "SELECT id, user_id FROM subjects WHERE id = ?",
                (parsed_subject_id,),
            ).fetchone()
            if subject_row is None:
                errors.append("Selected subject does not exist.")
            elif subject_row["user_id"] != user_id:
                abort(404)

        if not due_date_raw:
            errors.append("Due date is required.")
        else:
            try:
                parsed_date = date.fromisoformat(due_date_raw)
                due_date_raw = parsed_date.isoformat()
            except ValueError:
                errors.append("Due date must be a valid date (YYYY-MM-DD).")

        if priority not in ALLOWED_PRIORITIES:
            errors.append("Priority must be Low, Medium, or High.")

        if status not in ALLOWED_STATUSES:
            errors.append("Status must be Pending, In Progress, or Completed.")

        if est_error:
            errors.append(est_error)

        if errors:
            return errors, None

        return [], {
            "title": title,
            "description": description or None,
            "subject_id": parsed_subject_id,
            "due_date": due_date_raw,
            "priority": priority,
            "status": status,
            "estimated_minutes": estimated_minutes,
        }

    def _validate_recurring_form(
        form_data: dict[str, str], user_id: int
    ) -> tuple[list[str], Optional[dict[str, Any]]]:
        errors: list[str] = []
        title = form_data["title"]
        description = form_data["description"]
        subject_id_raw = form_data["subject_id"]
        priority = form_data["priority"]
        frequency = form_data["frequency"]
        interval_raw = form_data["interval_value"]
        start_raw = form_data["start_date"]
        end_raw = form_data["end_date"]
        est_error, estimated_minutes = _parse_estimated_minutes(
            form_data.get("estimated_minutes", "")
        )

        if not title:
            errors.append("Recurring title is required.")
        elif len(title) > 150:
            errors.append("Recurring title must be at most 150 characters.")

        if len(description) > 2000:
            errors.append("Description must be at most 2,000 characters.")

        parsed_subject_id: Optional[int] = None
        if not subject_id_raw:
            errors.append("Please select a subject.")
        else:
            try:
                parsed_subject_id = int(subject_id_raw)
            except ValueError:
                errors.append("Selected subject is invalid.")

        if parsed_subject_id is not None:
            db = database.get_db()
            subject_row = db.execute(
                "SELECT id, user_id FROM subjects WHERE id = ?",
                (parsed_subject_id,),
            ).fetchone()
            if subject_row is None:
                errors.append("Selected subject does not exist.")
            elif subject_row["user_id"] != user_id:
                abort(404)

        if priority not in ALLOWED_PRIORITIES:
            errors.append("Priority must be Low, Medium, or High.")

        if frequency not in RECURRENCE_FREQUENCIES:
            errors.append("Recurrence frequency must be daily, weekly, or monthly.")

        try:
            interval_value = int(interval_raw or "1")
            if interval_value < 1 or interval_value > 30:
                errors.append("Repeat interval must be between 1 and 30.")
        except ValueError:
            interval_value = 1
            errors.append("Repeat interval must be a whole number.")

        parsed_start: Optional[date] = None
        if not start_raw:
            errors.append("Start due date is required.")
        else:
            try:
                parsed_start = date.fromisoformat(start_raw)
            except ValueError:
                errors.append("Start due date must be a valid date (YYYY-MM-DD).")

        parsed_end: Optional[date] = None
        if end_raw:
            try:
                parsed_end = date.fromisoformat(end_raw)
            except ValueError:
                errors.append("End date must be a valid date (YYYY-MM-DD).")

        if parsed_start and parsed_end and parsed_end < parsed_start:
            errors.append("End date cannot be earlier than start date.")

        if est_error:
            errors.append(est_error)

        if errors or parsed_start is None:
            return errors, None

        return [], {
            "title": title,
            "description": description or None,
            "subject_id": parsed_subject_id,
            "priority": priority,
            "estimated_minutes": estimated_minutes,
            "frequency": frequency,
            "interval_value": interval_value,
            "start_date": parsed_start.isoformat(),
            "end_date": parsed_end.isoformat() if parsed_end else None,
        }

    # ------------------------------------------------------------------
    # Enterprise Liveness & Readiness Probes (zero PII exposed)
    # ------------------------------------------------------------------
    @app.route("/healthz")
    def healthz() -> Any:
        return (
            jsonify(
                {
                    "status": "ok",
                    "version": app.config.get("APP_VERSION", "2.1.0"),
                    "uptime_seconds": round(time.monotonic() - _started_at_monotonic, 1),
                }
            ),
            200,
        )

    @app.route("/readyz")
    def readyz() -> Any:
        checks: dict[str, Any] = {}
        ok = True
        try:
            db = database.get_db()
            db.execute("SELECT 1").fetchone()
            jm = str(db.execute("PRAGMA journal_mode").fetchone()[0]).upper()
            checks["database"] = {"ok": True, "journal_mode": jm}
        except Exception:
            checks["database"] = {"ok": False}
            ok = False

        for key in ("UPLOAD_FOLDER", "SUBMISSIONS_FOLDER", "MATERIALS_FOLDER", "BACKUP_FOLDER"):
            folder = Path(app.config[key])
            writable = False
            try:
                folder.mkdir(parents=True, exist_ok=True)
                writable = folder.is_dir()
            except OSError:
                writable = False
            checks[key.lower()] = {"ok": writable}
            if not writable:
                ok = False

        return (
            jsonify(
                {
                    "status": "ready" if ok else "degraded",
                    "version": app.config.get("APP_VERSION", "2.1.0"),
                    "checks": checks,
                }
            ),
            200 if ok else 503,
        )

    # ------------------------------------------------------------------
    # Read-Only Session-Authenticated API v1 (strictly RBAC-scoped)
    # ------------------------------------------------------------------
    @app.route("/api/v1/student/summary")
    def api_student_summary() -> Any:
        if g.user is None:
            return jsonify({"error": "Authentication required."}), 401
        if (g.user["role"] or "STUDENT").upper() != "STUDENT":
            return jsonify({"error": "Student access required."}), 403
        db = database.get_db()
        uid = int(g.user["id"])
        summary = get_student_official_summary(db, uid)
        return jsonify({
            "version": app.config.get("APP_VERSION", "2.2.0"),
            "student_id": uid,
            "summary": summary,
        }), 200

    @app.route("/api/v1/admin/overview")
    def api_admin_overview() -> Any:
        if g.user is None:
            return jsonify({"error": "Authentication required."}), 401
        if (g.user["role"] or "STUDENT").upper() != "ADMIN":
            return jsonify({"error": "Administrator access required."}), 403
        db = database.get_db()
        data = build_mentor_dashboard_data(db)
        return jsonify({
            "version": app.config.get("APP_VERSION", "3.0.0"),
            "cards": data["cards"],
            "attention_count": len(data["attention_students"]),
            "subject_count": len(data["subject_overview"]),
        }), 200

    @app.route("/api/v1/command-search")
    def api_command_search() -> Any:
        """Role-scoped live JSON endpoint powering the Ctrl+K Command Palette."""
        if g.user is None:
            return jsonify({"error": "Authentication required."}), 401
        q = (request.args.get("q") or "").strip()[:80]
        like = f"%{escape_like(q)}%"
        db = database.get_db()
        uid = int(g.user["id"])
        role = (g.user["role"] or "STUDENT").upper()
        items: list[dict[str, str]] = []

        if role == "ADMIN":
            nav = [
                ("Dashboard", "Mentor Command Center", url_for("admin.dashboard"), "Page"),
                ("Students", "Directory, Bulk CSV Import/Export", url_for("admin.students"), "Page"),
                ("Gradebook", "Marks Matrix & Letter Grades", url_for("admin.gradebook"), "Page"),
                ("Subjects", "Official Subjects & Enrollment", url_for("admin.subjects"), "Page"),
                ("Assignments", "Published & Draft Coursework", url_for("admin.assignments"), "Page"),
                ("Create Assignment", "New official coursework", url_for("admin.create_assignment"), "Action"),
                ("Submissions", "Evaluation Queue & Bulk Review", url_for("admin.submissions"), "Page"),
                ("Extension Requests", "Individual deadline overrides", url_for("admin.extension_requests"), "Page"),
                ("Messages Inbox", "Two-way student messages", url_for("admin.messages"), "Page"),
                ("Announcements", "Targeted class notices", url_for("admin.announcements"), "Page"),
                ("Analytics & Risk Radar", "At-risk early warnings", url_for("admin.analytics"), "Page"),
                ("Audit Log", "Security event history", url_for("admin.audit_logs"), "Page"),
                ("System Health & Backups", "WAL backups & telemetry", url_for("admin.system_health"), "Page"),
                ("Institutional Settings", "Branding & grading policy", url_for("admin.settings"), "Page"),
            ]
            for title, sub, href, kind in nav:
                if not q or q.lower() in (title + " " + sub).lower():
                    items.append({"title": title, "subtitle": sub, "url": href, "kind": kind})
            if q:
                for st in db.execute(
                    "SELECT id, name, usn FROM users WHERE role = 'STUDENT' AND (name LIKE ? ESCAPE '\\' OR COALESCE(usn,'') LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\') LIMIT 6",
                    (like, like, like),
                ).fetchall():
                    items.append({"title": st["name"], "subtitle": st["usn"] or "Student", "url": url_for("admin.student_detail", student_id=st["id"]), "kind": "Student"})
                for a in db.execute(
                    "SELECT oa.id, oa.title, s.code FROM official_assignments oa JOIN academic_subjects s ON s.id = oa.subject_id WHERE oa.title LIKE ? ESCAPE '\\' LIMIT 6",
                    (like,),
                ).fetchall():
                    items.append({"title": a["title"], "subtitle": a["code"], "url": url_for("admin.assignment_detail", assignment_id=a["id"]), "kind": "Assignment"})
        else:
            nav = [
                ("Dashboard", "Student Home & Radar", url_for("dashboard"), "Page"),
                ("My Assignments", "Official Coursework", url_for("student_v2.my_assignments"), "Page"),
                ("Assignment Board", "Kanban status view", url_for("student_v2.assignment_board"), "Page"),
                ("My Transcript", "CGPA, Letter Grades & Badges", url_for("student_v2.my_transcript"), "Page"),
                ("My Subjects", "Enrolled courses", url_for("student_v2.my_subjects"), "Page"),
                ("Announcements & Mentor Chat", "Notices & direct messages", url_for("student_v2.announcements"), "Page"),
                ("Personal Tasks", "Private workspace", url_for("assignments"), "Page"),
                ("Calendar", "Deadlines overview", url_for("calendar_view"), "Page"),
                ("Focus Timer", "Pomodoro study tracker", url_for("focus_timer"), "Page"),
                ("Personal Budget", "Private INR wallet & goals", url_for("budget.index"), "Private"),
                ("My Profile", "Identity & data export", url_for("student_v2.profile"), "Page"),
            ]
            for title, sub, href, kind in nav:
                if not q or q.lower() in (title + " " + sub).lower():
                    items.append({"title": title, "subtitle": sub, "url": href, "kind": kind})
            if q:
                for a in db.execute(
                    "SELECT oa.id, oa.title, s.code FROM assignment_recipients ar JOIN official_assignments oa ON oa.id = ar.assignment_id JOIN academic_subjects s ON s.id = oa.subject_id WHERE ar.student_id = ? AND oa.status = 'Published' AND oa.title LIKE ? ESCAPE '\\' LIMIT 6",
                    (uid, like),
                ).fetchall():
                    items.append({"title": a["title"], "subtitle": a["code"], "url": url_for("student_v2.my_assignment_detail", assignment_id=a["id"]), "kind": "Assignment"})
        return jsonify({"items": items[:18]}), 200

    # ------------------------------------------------------------------
    # Authentication routes
    # ------------------------------------------------------------------
    @app.route("/")
    def index() -> Any:
        if g.user is not None:
            if (g.user["role"] or "STUDENT").upper() == "ADMIN":
                return redirect(url_for("admin.dashboard"))
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.route("/register", methods=["GET", "POST"])
    def register() -> Any:
        if g.user is not None:
            if (g.user["role"] or "STUDENT").upper() == "ADMIN":
                return redirect(url_for("admin.dashboard"))
            return redirect(url_for("dashboard"))

        form_data = {"name": "", "email": "", "usn": "", "department": "", "semester": "", "section": ""}
        if request.method == "POST":
            # Rate limit public registration per IP
            if app.config.get("RATE_LIMIT_ENABLED", True) and not app.config.get("TESTING", False):
                ok_rl, retry_after = rate_limiter.allow(
                    f"reg:{request.remote_addr or 'local'}",
                    int(app.config.get("REGISTER_RATE_LIMIT_MAX", 10)),
                    int(app.config.get("REGISTER_RATE_LIMIT_WINDOW_SEC", 600)),
                )
                if not ok_rl:
                    return make_rate_limit_response(retry_after)

            name = request.form.get("name", "").strip()
            raw_email = request.form.get("email", "")
            usn = request.form.get("usn", "").strip().upper()
            department = request.form.get("department", "").strip()
            semester_raw = request.form.get("semester", "").strip()
            section = request.form.get("section", "").strip().upper()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            form_data = {
                "name": name,
                "email": normalize_email(raw_email),
                "usn": usn,
                "department": department,
                "semester": semester_raw,
                "section": section,
            }

            errors: list[str] = []
            if not name:
                errors.append("Full name is required.")
            elif len(name) > 100:
                errors.append("Full name must be at most 100 characters.")

            email_ok, email, email_err = validate_registration_email(raw_email)
            if not email_ok:
                errors.append(email_err)
            else:
                form_data["email"] = email

            if usn and len(usn) > 30:
                errors.append("USN / Student ID must be at most 30 characters.")

            semester: Optional[int] = None
            if semester_raw:
                try:
                    semester = int(semester_raw)
                    if not (1 <= semester <= 12):
                        raise ValueError
                except ValueError:
                    errors.append("Semester must be a number between 1 and 12.")

            if len(department) > 80:
                errors.append("Department must be at most 80 characters.")
            if len(section) > 20:
                errors.append("Section must be at most 20 characters.")

            pw_ok, pw_errs, _ = check_password_strength(password)
            if not pw_ok:
                errors.extend(pw_errs)
            elif password != confirm_password:
                errors.append("Passwords do not match.")

            db = database.get_db()
            if not errors:
                existing = db.execute(
                    "SELECT id FROM users WHERE LOWER(email) = LOWER(?)",
                    (email,),
                ).fetchone()
                if existing is not None:
                    errors.append("An account with this email already exists.")
            if not errors and usn:
                dup_usn = db.execute(
                    "SELECT id FROM users WHERE UPPER(usn) = UPPER(?)",
                    (usn,),
                ).fetchone()
                if dup_usn is not None:
                    errors.append("An account with this USN / Student ID already exists.")

            if errors:
                for err in errors:
                    flash(err, "error")
                return render_template("register.html", form_data=form_data)

            # SECURITY: Public registration strictly assigns role = 'STUDENT'.
            # Any client-supplied role parameter is completely ignored.
            password_hash = hash_password(password)
            ts = now_ist_iso()
            try:
                cursor = db.execute(
                    """
                    INSERT INTO users
                        (name, email, password_hash, role, is_active, usn, department, semester, section, session_version, created_at, updated_at)
                    VALUES (?, ?, ?, 'STUDENT', 1, ?, ?, ?, ?, 1, ?, ?)
                    """,
                    (
                        name,
                        email,
                        password_hash,
                        usn or None,
                        department or None,
                        semester,
                        section or None,
                        ts,
                        ts,
                    ),
                )
                new_uid = int(cursor.lastrowid)
                log_activity(
                    db,
                    new_uid,
                    "account_created",
                    "account",
                    f"Registered student account ({email}).",
                    new_uid,
                )
                log_audit(
                    db,
                    new_uid,
                    "STUDENT",
                    "student_registered",
                    "user",
                    f"New student account registered (id={new_uid}).",
                    new_uid,
                    request.remote_addr,
                )
                db.commit()
            except sqlite3.IntegrityError:
                flash("An account with this email or USN already exists.", "error")
                return render_template("register.html", form_data=form_data)

            flash(f"Registration successful! Please {app.config['AUTH_LABEL'].lower()}.", "success")
            return redirect(url_for("login"))

        return render_template("register.html", form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login() -> Any:
        if g.user is not None:
            if (g.user["role"] or "STUDENT").upper() == "ADMIN":
                return redirect(url_for("admin.dashboard"))
            return redirect(url_for("dashboard"))

        form_data = {"email": ""}
        if request.method == "POST":
            email = normalize_email(request.form.get("email", ""))
            password = request.form.get("password", "")
            form_data = {"email": email}

            # Rate limit login attempts per IP+email
            if app.config.get("RATE_LIMIT_ENABLED", True) and not app.config.get("TESTING", False):
                client_ip = request.remote_addr or "local"
                ok_ip, retry_ip = rate_limiter.allow(
                    f"login_ip:{client_ip}",
                    int(app.config.get("LOGIN_RATE_LIMIT_MAX", 10)) * 2,
                    int(app.config.get("LOGIN_RATE_LIMIT_WINDOW_SEC", 300)),
                )
                ok_acct, retry_acct = rate_limiter.allow(
                    f"login:{client_ip}:{email}",
                    int(app.config.get("LOGIN_RATE_LIMIT_MAX", 10)),
                    int(app.config.get("LOGIN_RATE_LIMIT_WINDOW_SEC", 300)),
                )
                if not ok_ip or not ok_acct:
                    return make_rate_limit_response(max(retry_ip, retry_acct))

            if not email or not password:
                flash("Invalid email or password.", "error")
                return render_template("login.html", form_data=form_data)

            db = database.get_db()
            # Grandfather ALL existing registered accounts regardless of email domain policy!
            user = db.execute(
                """
                SELECT id, name, email, password_hash, role, is_active,
                       session_version, failed_login_attempts, locked_until
                FROM users WHERE LOWER(email) = LOWER(?)
                """,
                (email,),
            ).fetchone()

            if user is None:
                flash("Invalid email or password.", "error")
                return render_template("login.html", form_data=form_data)

            # Temporary account lockout check after repeated failures
            if user["locked_until"]:
                try:
                    lock_dt = datetime.fromisoformat(str(user["locked_until"]))
                    if datetime.now() < lock_dt:
                        log_audit(
                            db, int(user["id"]), (user["role"] or "STUDENT").upper(),
                            "login_locked", "user",
                            f"Blocked login attempt on temporarily locked account id={user['id']}.",
                            int(user["id"]), request.remote_addr,
                        )
                        db.commit()
                        flash("Too many failed login attempts. Account temporarily locked for 15 minutes.", "error")
                        return render_template("login.html", form_data=form_data), 429
                except ValueError:
                    pass

            is_valid, needs_rehash = verify_password(user["password_hash"], password)
            if not is_valid:
                fails = int(user["failed_login_attempts"] or 0) + 1
                locked_until = None
                if fails >= 5:
                    locked_until = (datetime.now() + timedelta(minutes=15)).isoformat(timespec="seconds")
                db.execute(
                    "UPDATE users SET failed_login_attempts = ?, locked_until = ? WHERE id = ?",
                    (fails, locked_until, user["id"]),
                )
                log_audit(
                    db, int(user["id"]), (user["role"] or "STUDENT").upper(),
                    "login_locked" if locked_until else "login_failed", "user",
                    f"Failed login attempt #{fails} for account id={user['id']}" + (" (locked 15m)." if locked_until else "."),
                    int(user["id"]), request.remote_addr,
                )
                db.commit()
                flash("Invalid email or password.", "error")
                return render_template("login.html", form_data=form_data)

            if int(user["is_active"]) != 1:
                flash("Your account has been disabled. Please contact your mentor.", "error")
                return render_template("login.html", form_data=form_data), 403

            # Transparently upgrade legacy scrypt hash to Argon2id without resetting password!
            if needs_rehash:
                new_hash = hash_password(password)
                db.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ?",
                    (new_hash, user["id"]),
                )

            db.execute(
                """
                UPDATE users
                SET failed_login_attempts = 0, locked_until = NULL,
                    last_login_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now_ist_iso(), now_ist_iso(), user["id"]),
            )
            role = (user["role"] or "STUDENT").upper()
            log_audit(
                db,
                int(user["id"]),
                role,
                "login_success",
                "user",
                f"User id={user['id']} ({role}) logged in successfully.",
                int(user["id"]),
                request.remote_addr,
            )
            db.commit()

            # Rotate session completely on login to defeat session fixation
            now_ts = int(time.time())
            session.clear()
            session.permanent = True
            session["user_id"] = int(user["id"])
            session["session_version"] = int(user["session_version"] or 1)
            session["_csrf_token"] = secrets.token_urlsafe(32)
            session["_created_at"] = now_ts
            session["_last_seen"] = now_ts
            session["_ua_fp"] = session_fingerprint(request.headers.get("User-Agent", ""))

            flash(f"Welcome back, {user['name']}!", "success")
            if role == "ADMIN":
                return redirect(url_for("admin.dashboard"))
            return redirect(url_for("dashboard"))

        return render_template("login.html", form_data=form_data)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout() -> Any:
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @app.route("/dashboard")
    @login_required
    def dashboard() -> Any:
        db = database.get_db()
        user_id = g.user["id"]
        today = date.today()
        today_str = today.isoformat()
        week_end_str = (today + timedelta(days=7)).isoformat()

        stats_row = get_assignment_stats(db, user_id, today_str)

        upcoming_rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ?
              AND a.status != 'Completed'
              AND a.due_date >= ?
              AND a.due_date <= ?
            ORDER BY a.due_date ASC,
                     CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC,
                     a.id ASC
            LIMIT 5
            """,
            (user_id, today_str, week_end_str),
        ).fetchall()

        upcoming = []
        for row in upcoming_rows:
            due = date.fromisoformat(row["due_date"])
            upcoming.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "subject_name": row["subject_name"],
                    "subject_code": row["subject_code"],
                    "due_date": row["due_date"],
                    "priority": row["priority"],
                    "status": row["status"],
                    "estimated_minutes": row["estimated_minutes"],
                    "days_left": (due - today).days,
                }
            )

        overdue_rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ?
              AND a.status != 'Completed'
              AND a.due_date < ?
            ORDER BY a.due_date ASC, a.id ASC
            LIMIT 5
            """,
            (user_id, today_str),
        ).fetchall()

        overdue_items = []
        for row in overdue_rows:
            due = date.fromisoformat(row["due_date"])
            overdue_items.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "subject_name": row["subject_name"],
                    "due_date": row["due_date"],
                    "priority": row["priority"],
                    "status": row["status"],
                    "days_overdue": (today - due).days,
                }
            )

        active_rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ? AND a.status != 'Completed'
            """,
            (user_id,),
        ).fetchall()
        recommendations = rank_recommendations(active_rows, today=today, limit=5)
        radar_data = build_radar_data(active_rows, stats_row, today=today, limit=12)
        for node in radar_data["nodes"]:
            node["url"] = url_for("assignment_detail", assignment_id=node["id"])

        focus_total = int(
            db.execute(
                "SELECT COALESCE(SUM(duration_minutes), 0) AS mins "
                "FROM focus_sessions WHERE user_id = ? AND mode = 'focus'",
                (user_id,),
            ).fetchone()["mins"]
        )

        official_summary = None
        official_upcoming = []
        latest_announcements = []
        recent_feedback = []
        if (g.user["role"] or "STUDENT").upper() == "ADMIN":
            return redirect(url_for("admin.dashboard"))
        if (g.user["role"] or "STUDENT").upper() == "STUDENT":
            official_summary = get_student_official_summary(db, user_id)
            official_upcoming = db.execute(
                """
                SELECT oa.id, oa.title, oa.deadline_date, oa.deadline_time, oa.priority,
                       oa.max_marks, ar.progress_status, s.name AS subject_name, s.code AS subject_code
                FROM assignment_recipients ar
                JOIN official_assignments oa ON oa.id = ar.assignment_id
                JOIN academic_subjects s ON s.id = oa.subject_id
                WHERE ar.student_id = ? AND oa.status = 'Published'
                  AND ar.progress_status IN ('Assigned', 'In Progress', 'Returned for Revision')
                ORDER BY oa.deadline_date ASC, oa.deadline_time ASC
                LIMIT 5
                """,
                (user_id,),
            ).fetchall()
            latest_announcements = db.execute(
                """
                SELECT a.id, a.title, a.priority, a.created_at, a.is_pinned, ar.is_read
                FROM announcement_recipients ar
                JOIN announcements a ON a.id = ar.announcement_id
                WHERE ar.user_id = ? AND a.status = 'Published'
                ORDER BY a.is_pinned DESC, a.created_at DESC
                LIMIT 3
                """,
                (user_id,),
            ).fetchall()
            recent_feedback = db.execute(
                """
                SELECT sub.assignment_id, sub.marks, sub.feedback, sub.evaluation_status, sub.evaluated_at,
                       oa.title, oa.max_marks
                FROM submissions sub
                JOIN official_assignments oa ON oa.id = sub.assignment_id
                WHERE sub.student_id = ? AND sub.evaluation_status IN ('Evaluated', 'Returned for Revision')
                ORDER BY sub.evaluated_at DESC, sub.id DESC
                LIMIT 3
                """,
                (user_id,),
            ).fetchall()

        return render_template(
            "dashboard.html",
            stats=stats_row,
            upcoming=upcoming,
            overdue_items=overdue_items,
            recommendations=recommendations,
            radar_data=radar_data,
            focus_total_minutes=focus_total,
            official_summary=official_summary,
            official_upcoming=official_upcoming,
            latest_announcements=latest_announcements,
            recent_feedback=recent_feedback,
        )

    # ------------------------------------------------------------------
    # Subjects
    # ------------------------------------------------------------------
    @app.route("/subjects")
    @login_required
    def subjects() -> Any:
        user_id = g.user["id"]
        subject_list = _get_user_subjects(user_id)
        edit_subject = None
        edit_id_raw = request.args.get("edit", "").strip()
        if edit_id_raw:
            try:
                edit_id = int(edit_id_raw)
            except ValueError:
                abort(404)
            edit_subject = _get_owned_subject_or_404(edit_id, user_id)

        return render_template(
            "subjects.html",
            subjects=subject_list,
            add_form={"subject_name": "", "subject_code": ""},
            edit_subject=edit_subject,
            edit_form=(
                {
                    "subject_name": edit_subject["subject_name"],
                    "subject_code": edit_subject["subject_code"] or "",
                }
                if edit_subject is not None
                else None
            ),
        )

    @app.route("/subjects/add", methods=["POST"])
    @login_required
    def add_subject() -> Any:
        user_id = g.user["id"]
        subject_name = request.form.get("subject_name", "").strip()
        subject_code = request.form.get("subject_code", "").strip()
        add_form = {"subject_name": subject_name, "subject_code": subject_code}

        errors: list[str] = []
        if not subject_name:
            errors.append("Subject name is required.")
        elif len(subject_name) > 100:
            errors.append("Subject name must be at most 100 characters.")

        if len(subject_code) > 30:
            errors.append("Subject code must be at most 30 characters.")

        db = database.get_db()
        if not errors:
            existing = db.execute(
                "SELECT id FROM subjects WHERE user_id = ? AND subject_name = ?",
                (user_id, subject_name),
            ).fetchone()
            if existing is not None:
                errors.append("You already have a subject with this name.")

        if errors:
            for err in errors:
                flash(err, "error")
            return render_template(
                "subjects.html",
                subjects=_get_user_subjects(user_id),
                add_form=add_form,
                edit_subject=None,
                edit_form=None,
            )

        try:
            cursor = db.execute(
                "INSERT INTO subjects (user_id, subject_name, subject_code) VALUES (?, ?, ?)",
                (user_id, subject_name, subject_code or None),
            )
            log_activity(
                db,
                user_id,
                "subject_created",
                "subject",
                f"Added subject '{subject_name}'"
                + (f" ({subject_code})" if subject_code else "")
                + ".",
                cursor.lastrowid,
            )
            db.commit()
        except sqlite3.IntegrityError:
            flash("You already have a subject with this name.", "error")
            return render_template(
                "subjects.html",
                subjects=_get_user_subjects(user_id),
                add_form=add_form,
                edit_subject=None,
                edit_form=None,
            )

        flash("Subject added successfully.", "success")
        return redirect(url_for("subjects"))

    @app.route("/subjects/edit/<int:subject_id>", methods=["POST"])
    @login_required
    def edit_subject(subject_id: int) -> Any:
        user_id = g.user["id"]
        subject = _get_owned_subject_or_404(subject_id, user_id)

        subject_name = request.form.get("subject_name", "").strip()
        subject_code = request.form.get("subject_code", "").strip()
        edit_form = {"subject_name": subject_name, "subject_code": subject_code}

        errors: list[str] = []
        if not subject_name:
            errors.append("Subject name is required.")
        elif len(subject_name) > 100:
            errors.append("Subject name must be at most 100 characters.")

        if len(subject_code) > 30:
            errors.append("Subject code must be at most 30 characters.")

        db = database.get_db()
        if not errors:
            duplicate = db.execute(
                "SELECT id FROM subjects WHERE user_id = ? AND subject_name = ? AND id != ?",
                (user_id, subject_name, subject_id),
            ).fetchone()
            if duplicate is not None:
                errors.append("You already have another subject with this name.")

        if errors:
            for err in errors:
                flash(err, "error")
            return render_template(
                "subjects.html",
                subjects=_get_user_subjects(user_id),
                add_form={"subject_name": "", "subject_code": ""},
                edit_subject=subject,
                edit_form=edit_form,
            )

        try:
            db.execute(
                "UPDATE subjects SET subject_name = ?, subject_code = ? "
                "WHERE id = ? AND user_id = ?",
                (subject_name, subject_code or None, subject_id, user_id),
            )
            log_activity(
                db,
                user_id,
                "subject_updated",
                "subject",
                f"Updated subject '{subject_name}'.",
                subject_id,
            )
            db.commit()
        except sqlite3.IntegrityError:
            flash("You already have another subject with this name.", "error")
            return render_template(
                "subjects.html",
                subjects=_get_user_subjects(user_id),
                add_form={"subject_name": "", "subject_code": ""},
                edit_subject=subject,
                edit_form=edit_form,
            )

        flash("Subject updated successfully.", "success")
        return redirect(url_for("subjects"))

    @app.route("/subjects/delete/<int:subject_id>", methods=["POST"])
    @login_required
    def delete_subject(subject_id: int) -> Any:
        user_id = g.user["id"]
        subject = _get_owned_subject_or_404(subject_id, user_id)

        db = database.get_db()
        count_row = db.execute(
            "SELECT COUNT(*) AS cnt FROM assignments WHERE subject_id = ? AND user_id = ?",
            (subject_id, user_id),
        ).fetchone()
        rule_count = db.execute(
            "SELECT COUNT(*) AS cnt FROM recurring_rules WHERE subject_id = ? AND user_id = ?",
            (subject_id, user_id),
        ).fetchone()
        if count_row["cnt"] > 0 or rule_count["cnt"] > 0:
            flash("Delete or reassign its assignments first.", "error")
            return redirect(url_for("subjects"))

        try:
            db.execute(
                "DELETE FROM subjects WHERE id = ? AND user_id = ?",
                (subject_id, user_id),
            )
            log_activity(
                db,
                user_id,
                "subject_deleted",
                "subject",
                f"Deleted subject '{subject['subject_name']}'.",
                subject_id,
            )
            db.commit()
        except sqlite3.IntegrityError:
            flash("Delete or reassign its assignments first.", "error")
            return redirect(url_for("subjects"))

        flash("Subject deleted.", "success")
        return redirect(url_for("subjects"))

    # ------------------------------------------------------------------
    # Assignments list, CRUD, search/filter/sort, and detail page
    # ------------------------------------------------------------------
    @app.route("/assignments")
    @login_required
    def assignments() -> Any:
        user_id = g.user["id"]
        today = date.today()
        today_str = today.isoformat()

        q = request.args.get("q", "").strip()
        subject_filter = request.args.get("subject_id", "").strip()
        status_filter = request.args.get("status", "").strip()
        priority_filter = request.args.get("priority", "").strip()
        deadline_filter = request.args.get("deadline", "").strip()
        due_from = request.args.get("due_from", "").strip()
        due_to = request.args.get("due_to", "").strip()
        overdue_only = request.args.get("overdue", "").strip().lower() in {
            "1",
            "true",
            "on",
            "yes",
        }
        sort_key = request.args.get("sort", "due_asc").strip()
        if sort_key not in SORT_OPTIONS:
            sort_key = "due_asc"

        conditions = ["a.user_id = ?"]
        params: list[Any] = [user_id]

        if q:
            like_pattern = f"%{_escape_like(q)}%"
            conditions.append(
                "("
                "a.title LIKE ? ESCAPE '\\' OR "
                "COALESCE(a.description, '') LIKE ? ESCAPE '\\' OR "
                "s.subject_name LIKE ? ESCAPE '\\' OR "
                "COALESCE(s.subject_code, '') LIKE ? ESCAPE '\\'"
                ")"
            )
            params.extend([like_pattern, like_pattern, like_pattern, like_pattern])

        if subject_filter:
            try:
                parsed_subject = int(subject_filter)
                conditions.append("a.subject_id = ?")
                params.append(parsed_subject)
            except ValueError:
                subject_filter = ""

        if status_filter in ALLOWED_STATUSES:
            conditions.append("a.status = ?")
            params.append(status_filter)
        else:
            status_filter = ""

        if priority_filter in ALLOWED_PRIORITIES:
            conditions.append("a.priority = ?")
            params.append(priority_filter)
        else:
            priority_filter = ""

        if overdue_only or deadline_filter == "overdue":
            conditions.append("a.due_date < ? AND a.status != 'Completed'")
            params.append(today_str)
            overdue_only = True
        elif deadline_filter == "today":
            conditions.append("a.due_date = ?")
            params.append(today_str)
        elif deadline_filter == "week":
            conditions.append("a.due_date >= ? AND a.due_date <= ?")
            params.extend([today_str, (today + timedelta(days=7)).isoformat()])
        elif deadline_filter == "upcoming":
            conditions.append("a.due_date >= ? AND a.status != 'Completed'")
            params.append(today_str)
        else:
            deadline_filter = ""

        if due_from:
            try:
                due_from = date.fromisoformat(due_from).isoformat()
                conditions.append("a.due_date >= ?")
                params.append(due_from)
            except ValueError:
                due_from = ""

        if due_to:
            try:
                due_to = date.fromisoformat(due_to).isoformat()
                conditions.append("a.due_date <= ?")
                params.append(due_to)
            except ValueError:
                due_to = ""

        where_clause = " AND ".join(conditions)
        order_clause = SORT_OPTIONS[sort_key]

        db = database.get_db()
        rows = db.execute(
            f"""
            SELECT a.*, s.subject_name, s.subject_code,
                   (SELECT COUNT(*) FROM subtasks st WHERE st.assignment_id = a.id AND st.user_id = a.user_id) AS subtask_total,
                   (SELECT COALESCE(SUM(st.is_completed), 0) FROM subtasks st WHERE st.assignment_id = a.id AND st.user_id = a.user_id) AS subtask_done,
                   (SELECT COUNT(*) FROM attachments att WHERE att.assignment_id = a.id AND att.user_id = a.user_id) AS attachment_count
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE {where_clause}
            ORDER BY {order_clause}
            """,
            params,
        ).fetchall()

        assignment_items = []
        for row in rows:
            is_overdue = row["due_date"] < today_str and row["status"] != "Completed"
            urgency_score, urgency_reason = score_assignment(row, today=today)
            sub_total = int(row["subtask_total"] or 0)
            sub_done = int(row["subtask_done"] or 0)
            assignment_items.append(
                {
                    "id": row["id"],
                    "subject_id": row["subject_id"],
                    "subject_name": row["subject_name"],
                    "subject_code": row["subject_code"],
                    "title": row["title"],
                    "description": row["description"] or "",
                    "due_date": row["due_date"],
                    "priority": row["priority"],
                    "status": row["status"],
                    "estimated_minutes": int(row["estimated_minutes"] or 0),
                    "recurring_rule_id": row["recurring_rule_id"],
                    "subtask_total": sub_total,
                    "subtask_done": sub_done,
                    "subtask_pct": round((sub_done * 100) / sub_total) if sub_total > 0 else 0,
                    "attachment_count": int(row["attachment_count"] or 0),
                    "urgency_score": urgency_score,
                    "urgency_reason": urgency_reason,
                    "is_overdue": is_overdue,
                }
            )

        if sort_key == "urgency":
            assignment_items.sort(
                key=lambda item: (-item["urgency_score"], item["due_date"], item["id"])
            )

        only_overdue_view = (
            overdue_only
            and not q
            and not subject_filter
            and not status_filter
            and not priority_filter
            and not due_from
            and not due_to
        )
        only_status_view = (
            bool(status_filter)
            and not overdue_only
            and not q
            and not subject_filter
            and not priority_filter
            and not deadline_filter
            and not due_from
            and not due_to
        )
        has_any_filter = bool(
            q
            or subject_filter
            or status_filter
            or priority_filter
            or deadline_filter
            or due_from
            or due_to
            or overdue_only
        )
        if only_overdue_view:
            empty_message = "No overdue assignments."
        elif only_status_view and status_filter == "Pending":
            empty_message = "No pending assignments."
        elif only_status_view and status_filter == "In Progress":
            empty_message = "No assignments are in progress."
        elif only_status_view and status_filter == "Completed":
            empty_message = "No completed assignments."
        elif not has_any_filter:
            empty_message = "No assignments yet."
        else:
            empty_message = "No assignments match your current view."

        return render_template(
            "assignments.html",
            assignments=assignment_items,
            subjects=_get_user_subjects(user_id),
            empty_message=empty_message,
            has_any_filter=has_any_filter,
            filters={
                "q": q,
                "subject_id": subject_filter,
                "status": status_filter,
                "priority": priority_filter,
                "deadline": deadline_filter,
                "due_from": due_from,
                "due_to": due_to,
                "overdue": overdue_only,
                "sort": sort_key,
            },
        )

    @app.route("/assignments/<int:assignment_id>")
    @login_required
    def assignment_detail(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)
        db = database.get_db()
        today = date.today()
        today_str = today.isoformat()

        subtasks = db.execute(
            """
            SELECT * FROM subtasks
            WHERE assignment_id = ? AND user_id = ?
            ORDER BY is_completed ASC, id ASC
            """,
            (assignment_id, user_id),
        ).fetchall()
        sub_total = len(subtasks)
        sub_done = sum(1 for st in subtasks if st["is_completed"])
        sub_pct = round((sub_done * 100) / sub_total) if sub_total > 0 else 0

        attachments = db.execute(
            """
            SELECT * FROM attachments
            WHERE assignment_id = ? AND user_id = ?
            ORDER BY uploaded_at DESC, id DESC
            """,
            (assignment_id, user_id),
        ).fetchall()

        focus_sessions = db.execute(
            """
            SELECT * FROM focus_sessions
            WHERE assignment_id = ? AND user_id = ?
            ORDER BY completed_at DESC, id DESC
            LIMIT 10
            """,
            (assignment_id, user_id),
        ).fetchall()
        focus_minutes = int(
            db.execute(
                "SELECT COALESCE(SUM(duration_minutes), 0) AS mins "
                "FROM focus_sessions WHERE assignment_id = ? AND user_id = ? AND mode = 'focus'",
                (assignment_id, user_id),
            ).fetchone()["mins"]
        )

        activities = db.execute(
            """
            SELECT action, description, created_at
            FROM activity_logs
            WHERE user_id = ? AND entity_type IN ('assignment', 'subtask', 'attachment', 'focus')
              AND entity_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 12
            """,
            (user_id, assignment_id),
        ).fetchall()

        is_overdue = assignment["due_date"] < today_str and assignment["status"] != "Completed"
        due = date.fromisoformat(assignment["due_date"])
        days_diff = (due - today).days
        urgency_score, urgency_reason = score_assignment(assignment, today=today)

        recurring_rule = None
        if assignment["recurring_rule_id"]:
            recurring_rule = db.execute(
                "SELECT * FROM recurring_rules WHERE id = ? AND user_id = ?",
                (assignment["recurring_rule_id"], user_id),
            ).fetchone()

        return render_template(
            "assignment_detail.html",
            assignment=assignment,
            is_overdue=is_overdue,
            days_diff=days_diff,
            urgency_score=urgency_score,
            urgency_reason=urgency_reason,
            subtasks=subtasks,
            sub_total=sub_total,
            sub_done=sub_done,
            sub_pct=sub_pct,
            attachments=attachments,
            focus_sessions=focus_sessions,
            focus_minutes=focus_minutes,
            activities=activities,
            recurring_rule=recurring_rule,
            allowed_extensions=sorted(app.config["ALLOWED_ATTACHMENT_EXTENSIONS"]),
        )

    @app.route("/assignments/add", methods=["GET", "POST"])
    @login_required
    def add_assignment() -> Any:
        user_id = g.user["id"]
        subject_list = _get_user_subjects(user_id)
        prefill_due = request.args.get("due_date", "").strip()
        try:
            prefill_due = date.fromisoformat(prefill_due).isoformat() if prefill_due else date.today().isoformat()
        except ValueError:
            prefill_due = date.today().isoformat()

        form_data = {
            "title": "",
            "description": "",
            "subject_id": "",
            "due_date": prefill_due,
            "priority": "Medium",
            "status": "Pending",
            "estimated_minutes": "60",
            "recurrence_frequency": "",
            "recurrence_interval": "1",
            "recurrence_end_date": "",
        }

        if request.method == "POST":
            form_data = {
                "title": request.form.get("title", "").strip(),
                "description": request.form.get("description", "").strip(),
                "subject_id": request.form.get("subject_id", "").strip(),
                "due_date": request.form.get("due_date", "").strip(),
                "priority": request.form.get("priority", "Medium").strip(),
                "status": request.form.get("status", "Pending").strip(),
                "estimated_minutes": request.form.get("estimated_minutes", "60").strip(),
                "recurrence_frequency": request.form.get("recurrence_frequency", "").strip(),
                "recurrence_interval": request.form.get("recurrence_interval", "1").strip(),
                "recurrence_end_date": request.form.get("recurrence_end_date", "").strip(),
            }
            errors, cleaned = _validate_assignment_form(form_data, user_id)

            rec_freq = form_data["recurrence_frequency"]
            rec_cleaned = None
            if rec_freq:
                rec_errors, rec_cleaned = _validate_recurring_form(
                    {
                        "title": form_data["title"],
                        "description": form_data["description"],
                        "subject_id": form_data["subject_id"],
                        "priority": form_data["priority"],
                        "estimated_minutes": form_data["estimated_minutes"],
                        "frequency": rec_freq,
                        "interval_value": form_data["recurrence_interval"],
                        "start_date": form_data["due_date"],
                        "end_date": form_data["recurrence_end_date"],
                    },
                    user_id,
                )
                errors.extend(e for e in rec_errors if e not in errors)

            if errors or cleaned is None:
                for err in errors:
                    flash(err, "error")
                return render_template(
                    "assignment_form.html",
                    mode="add",
                    assignment=None,
                    subjects=subject_list,
                    form_data=form_data,
                )

            db = database.get_db()
            completed_at = "CURRENT_TIMESTAMP" if cleaned["status"] == "Completed" else "NULL"

            recurring_rule_id = None
            if rec_cleaned is not None:
                rule_cursor = db.execute(
                    """
                    INSERT INTO recurring_rules
                        (user_id, subject_id, title, description, priority, estimated_minutes,
                         frequency, interval_value, start_date, next_due_date, end_date, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        user_id,
                        rec_cleaned["subject_id"],
                        rec_cleaned["title"],
                        rec_cleaned["description"],
                        rec_cleaned["priority"],
                        rec_cleaned["estimated_minutes"],
                        rec_cleaned["frequency"],
                        rec_cleaned["interval_value"],
                        rec_cleaned["start_date"],
                        rec_cleaned["start_date"],
                        rec_cleaned["end_date"],
                    ),
                )
                recurring_rule_id = rule_cursor.lastrowid
                log_activity(
                    db,
                    user_id,
                    "recurring_created",
                    "recurring",
                    f"Created {rec_cleaned['frequency']} recurring rule '{rec_cleaned['title']}'.",
                    recurring_rule_id,
                )

            cursor = db.execute(
                f"""
                INSERT INTO assignments
                    (user_id, subject_id, title, description, due_date, priority, status,
                     estimated_minutes, completed_at, recurring_rule_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, {completed_at}, ?)
                """,
                (
                    user_id,
                    cleaned["subject_id"],
                    cleaned["title"],
                    cleaned["description"],
                    cleaned["due_date"],
                    cleaned["priority"],
                    cleaned["status"],
                    cleaned["estimated_minutes"],
                    recurring_rule_id,
                ),
            )
            new_id = cursor.lastrowid
            log_activity(
                db,
                user_id,
                "created",
                "assignment",
                f"Created assignment '{cleaned['title']}' (due {cleaned['due_date']}, {cleaned['priority']} priority).",
                new_id,
            )
            db.commit()

            if recurring_rule_id is not None:
                sync_recurring_assignments(db, user_id)

            flash("Assignment added successfully.", "success")
            return redirect(url_for("assignments"))

        return render_template(
            "assignment_form.html",
            mode="add",
            assignment=None,
            subjects=subject_list,
            form_data=form_data,
        )

    @app.route("/assignments/edit/<int:assignment_id>", methods=["GET", "POST"])
    @login_required
    def edit_assignment(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)
        subject_list = _get_user_subjects(user_id)

        form_data = {
            "title": assignment["title"],
            "description": assignment["description"] or "",
            "subject_id": str(assignment["subject_id"]),
            "due_date": assignment["due_date"],
            "priority": assignment["priority"],
            "status": assignment["status"],
            "estimated_minutes": str(assignment["estimated_minutes"] or 0),
        }

        if request.method == "POST":
            form_data = {
                "title": request.form.get("title", "").strip(),
                "description": request.form.get("description", "").strip(),
                "subject_id": request.form.get("subject_id", "").strip(),
                "due_date": request.form.get("due_date", "").strip(),
                "priority": request.form.get("priority", "").strip(),
                "status": request.form.get("status", "").strip(),
                "estimated_minutes": request.form.get(
                    "estimated_minutes", str(assignment["estimated_minutes"] or 60)
                ).strip(),
            }
            errors, cleaned = _validate_assignment_form(form_data, user_id)
            if errors or cleaned is None:
                for err in errors:
                    flash(err, "error")
                return render_template(
                    "assignment_form.html",
                    mode="edit",
                    assignment=assignment,
                    subjects=subject_list,
                    form_data=form_data,
                )

            db = database.get_db()
            was_completed = assignment["status"] == "Completed"
            now_completed = cleaned["status"] == "Completed"
            if now_completed and not was_completed:
                completed_expr = "CURRENT_TIMESTAMP"
            elif not now_completed:
                completed_expr = "NULL"
            else:
                completed_expr = "completed_at"

            db.execute(
                f"""
                UPDATE assignments
                SET subject_id = ?, title = ?, description = ?, due_date = ?,
                    priority = ?, status = ?, estimated_minutes = ?,
                    completed_at = {completed_expr}, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                """,
                (
                    cleaned["subject_id"],
                    cleaned["title"],
                    cleaned["description"],
                    cleaned["due_date"],
                    cleaned["priority"],
                    cleaned["status"],
                    cleaned["estimated_minutes"],
                    assignment_id,
                    user_id,
                ),
            )
            action = "completed" if (now_completed and not was_completed) else "updated"
            log_activity(
                db,
                user_id,
                action,
                "assignment",
                f"Updated assignment '{cleaned['title']}' ({cleaned['status']}, due {cleaned['due_date']}).",
                assignment_id,
            )
            db.commit()
            flash("Assignment updated successfully.", "success")
            return redirect(url_for("assignments"))

        return render_template(
            "assignment_form.html",
            mode="edit",
            assignment=assignment,
            subjects=subject_list,
            form_data=form_data,
        )

    @app.route("/assignments/delete/<int:assignment_id>", methods=["POST"])
    @login_required
    def delete_assignment(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)

        db = database.get_db()
        att_rows = db.execute(
            "SELECT stored_filename FROM attachments WHERE assignment_id = ? AND user_id = ?",
            (assignment_id, user_id),
        ).fetchall()

        db.execute(
            "DELETE FROM assignments WHERE id = ? AND user_id = ?",
            (assignment_id, user_id),
        )
        log_activity(
            db,
            user_id,
            "deleted",
            "assignment",
            f"Deleted assignment '{assignment['title']}'.",
            assignment_id,
        )
        db.commit()

        for att in att_rows:
            _remove_file_if_exists(att["stored_filename"])

        flash("Assignment deleted.", "success")
        return redirect(url_for("assignments"))

    @app.route("/assignments/status/<int:assignment_id>", methods=["POST"])
    @login_required
    def update_assignment_status(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)

        new_status = request.form.get("status", "").strip()
        if new_status not in ALLOWED_STATUSES:
            flash("Invalid assignment status.", "error")
            return redirect(url_for("assignments"))

        db = database.get_db()
        if new_status == "Completed":
            completed_expr = (
                "completed_at"
                if assignment["status"] == "Completed"
                else "CURRENT_TIMESTAMP"
            )
        else:
            completed_expr = "NULL"

        db.execute(
            f"UPDATE assignments SET status = ?, completed_at = {completed_expr}, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (new_status, assignment_id, user_id),
        )
        action = "completed" if new_status == "Completed" else "status_changed"
        log_activity(
            db,
            user_id,
            action,
            "assignment",
            f"Marked '{assignment['title']}' as {new_status}.",
            assignment_id,
        )
        db.commit()
        flash(f"Assignment marked as {new_status}.", "success")

        return_to = request.form.get("return_to", "assignments").strip()
        if return_to == "dashboard":
            return redirect(url_for("dashboard"))
        if return_to == "deadlines":
            return redirect(url_for("deadlines"))
        if return_to == "detail":
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))
        return redirect(url_for("assignments"))

    # ------------------------------------------------------------------
    # Subtask checklist (Feature G)
    # ------------------------------------------------------------------
    @app.route("/assignments/<int:assignment_id>/subtasks/add", methods=["POST"])
    @login_required
    def add_subtask(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)
        title = request.form.get("title", "").strip()

        if not title:
            flash("Subtask title is required.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))
        if len(title) > 160:
            flash("Subtask title must be at most 160 characters.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))

        db = database.get_db()
        db.execute(
            "INSERT INTO subtasks (assignment_id, user_id, title) VALUES (?, ?, ?)",
            (assignment_id, user_id, title),
        )
        log_activity(
            db,
            user_id,
            "subtask_added",
            "subtask",
            f"Added subtask '{title}' to '{assignment['title']}'.",
            assignment_id,
        )
        db.commit()
        flash("Subtask added.", "success")
        return redirect(url_for("assignment_detail", assignment_id=assignment_id))

    @app.route("/subtasks/<int:subtask_id>/toggle", methods=["POST"])
    @login_required
    def toggle_subtask(subtask_id: int) -> Any:
        user_id = g.user["id"]
        subtask = _get_owned_subtask_or_404(subtask_id, user_id)
        new_state = 0 if subtask["is_completed"] else 1

        db = database.get_db()
        db.execute(
            "UPDATE subtasks SET is_completed = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND user_id = ?",
            (new_state, subtask_id, user_id),
        )
        state_word = "completed" if new_state else "reopened"
        log_activity(
            db,
            user_id,
            "subtask_updated",
            "subtask",
            f"Marked subtask '{subtask['title']}' as {state_word}.",
            subtask["assignment_id"],
        )
        db.commit()
        return redirect(url_for("assignment_detail", assignment_id=subtask["assignment_id"]))

    @app.route("/subtasks/<int:subtask_id>/edit", methods=["POST"])
    @login_required
    def edit_subtask(subtask_id: int) -> Any:
        user_id = g.user["id"]
        subtask = _get_owned_subtask_or_404(subtask_id, user_id)
        title = request.form.get("title", "").strip()

        if not title or len(title) > 160:
            flash("Subtask title must be between 1 and 160 characters.", "error")
            return redirect(url_for("assignment_detail", assignment_id=subtask["assignment_id"]))

        db = database.get_db()
        db.execute(
            "UPDATE subtasks SET title = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND user_id = ?",
            (title, subtask_id, user_id),
        )
        log_activity(
            db,
            user_id,
            "subtask_updated",
            "subtask",
            f"Renamed subtask to '{title}'.",
            subtask["assignment_id"],
        )
        db.commit()
        flash("Subtask updated.", "success")
        return redirect(url_for("assignment_detail", assignment_id=subtask["assignment_id"]))

    @app.route("/subtasks/<int:subtask_id>/delete", methods=["POST"])
    @login_required
    def delete_subtask(subtask_id: int) -> Any:
        user_id = g.user["id"]
        subtask = _get_owned_subtask_or_404(subtask_id, user_id)

        db = database.get_db()
        db.execute(
            "DELETE FROM subtasks WHERE id = ? AND user_id = ?",
            (subtask_id, user_id),
        )
        log_activity(
            db,
            user_id,
            "subtask_deleted",
            "subtask",
            f"Deleted subtask '{subtask['title']}'.",
            subtask["assignment_id"],
        )
        db.commit()
        flash("Subtask deleted.", "success")
        return redirect(url_for("assignment_detail", assignment_id=subtask["assignment_id"]))

    # ------------------------------------------------------------------
    # Local file attachments (Feature H)
    # ------------------------------------------------------------------
    @app.route("/assignments/<int:assignment_id>/attachments/upload", methods=["POST"])
    @login_required
    def upload_attachment(assignment_id: int) -> Any:
        user_id = g.user["id"]
        assignment = _get_owned_assignment_or_404(assignment_id, user_id)

        file_obj = request.files.get("file")
        if file_obj is None or not file_obj.filename or not file_obj.filename.strip():
            flash("Please choose a file to upload.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))

        raw_name = file_obj.filename.strip()
        if not is_allowed_filename(raw_name, app.config["ALLOWED_ATTACHMENT_EXTENSIONS"]):
            flash("Unsupported file type. Allowed: PDF, images, Office docs, TXT, MD, CSV, ZIP.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))

        display_name = safe_original_filename(raw_name)
        ext = raw_name.rsplit(".", 1)[1].lower()
        stored_name = f"{uuid.uuid4().hex}.{ext}"
        dest_path = _safe_upload_path(stored_name)

        file_obj.save(dest_path)
        file_size = dest_path.stat().st_size
        if file_size == 0:
            _remove_file_if_exists(stored_name)
            flash("Cannot attach an empty file.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))

        max_bytes = int(app.config["MAX_CONTENT_LENGTH"])
        if file_size > max_bytes:
            _remove_file_if_exists(stored_name)
            flash("File exceeds the 10 MB size limit.", "error")
            return redirect(url_for("assignment_detail", assignment_id=assignment_id))

        guessed_type = mimetypes.guess_type(display_name)[0] or "application/octet-stream"
        db = database.get_db()
        db.execute(
            """
            INSERT INTO attachments
                (assignment_id, user_id, original_filename, stored_filename, content_type, file_size)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (assignment_id, user_id, display_name, stored_name, guessed_type, file_size),
        )
        log_activity(
            db,
            user_id,
            "attachment_added",
            "attachment",
            f"Attached file '{display_name}' ({format_file_size(file_size)}) to '{assignment['title']}'.",
            assignment_id,
        )
        db.commit()
        flash(f"Attached '{display_name}'.", "success")
        return redirect(url_for("assignment_detail", assignment_id=assignment_id))

    @app.route("/attachments/<int:attachment_id>/download")
    @login_required
    def download_attachment(attachment_id: int) -> Any:
        user_id = g.user["id"]
        att = _get_owned_attachment_or_404(attachment_id, user_id)
        file_path = _safe_upload_path(att["stored_filename"])
        if not file_path.is_file():
            abort(404)

        return send_file(
            file_path,
            mimetype=att["content_type"] or "application/octet-stream",
            as_attachment=True,
            download_name=safe_original_filename(att["original_filename"]),
        )

    @app.route("/attachments/<int:attachment_id>/delete", methods=["POST"])
    @login_required
    def delete_attachment(attachment_id: int) -> Any:
        user_id = g.user["id"]
        att = _get_owned_attachment_or_404(attachment_id, user_id)

        db = database.get_db()
        db.execute(
            "DELETE FROM attachments WHERE id = ? AND user_id = ?",
            (attachment_id, user_id),
        )
        log_activity(
            db,
            user_id,
            "attachment_deleted",
            "attachment",
            f"Removed attachment '{att['original_filename']}'.",
            att["assignment_id"],
        )
        db.commit()
        _remove_file_if_exists(att["stored_filename"])
        flash("Attachment removed.", "success")
        return redirect(url_for("assignment_detail", assignment_id=att["assignment_id"]))

    # ------------------------------------------------------------------
    # Deadlines (existing)
    # ------------------------------------------------------------------
    @app.route("/deadlines")
    @login_required
    def deadlines() -> Any:
        user_id = g.user["id"]
        today = date.today()
        today_str = today.isoformat()

        db = database.get_db()
        rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ? AND a.status != 'Completed'
            ORDER BY a.due_date ASC,
                     CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC,
                     a.id ASC
            """,
            (user_id,),
        ).fetchall()

        overdue_list = []
        upcoming_list = []
        for row in rows:
            due = date.fromisoformat(row["due_date"])
            item = {
                "id": row["id"],
                "title": row["title"],
                "subject_name": row["subject_name"],
                "subject_code": row["subject_code"],
                "due_date": row["due_date"],
                "priority": row["priority"],
                "status": row["status"],
                "estimated_minutes": row["estimated_minutes"],
            }
            if row["due_date"] < today_str:
                item["days_overdue"] = (today - due).days
                overdue_list.append(item)
            else:
                item["days_left"] = (due - today).days
                upcoming_list.append(item)

        return render_template(
            "deadlines.html",
            overdue_list=overdue_list,
            upcoming_list=upcoming_list,
        )

    # ------------------------------------------------------------------
    # Notification Centre (Feature C)
    # ------------------------------------------------------------------
    @app.route("/notifications")
    @login_required
    def notifications() -> Any:
        user_id = g.user["id"]
        show_filter = request.args.get("filter", "all").strip()
        db = database.get_db()

        if show_filter == "unread":
            rows = db.execute(
                """
                SELECT n.*, a.due_date AS assignment_due_date, a.status AS assignment_status
                FROM notifications n
                LEFT JOIN assignments a ON a.id = n.assignment_id AND a.user_id = n.user_id
                WHERE n.user_id = ? AND n.is_read = 0
                ORDER BY n.created_at DESC, n.id DESC
                """,
                (user_id,),
            ).fetchall()
        else:
            show_filter = "all"
            rows = db.execute(
                """
                SELECT n.*, a.due_date AS assignment_due_date, a.status AS assignment_status
                FROM notifications n
                LEFT JOIN assignments a ON a.id = n.assignment_id AND a.user_id = n.user_id
                WHERE n.user_id = ?
                ORDER BY n.is_read ASC, n.created_at DESC, n.id DESC
                """,
                (user_id,),
            ).fetchall()

        return render_template(
            "notifications.html",
            notifications=rows,
            show_filter=show_filter,
        )

    @app.route("/notifications/preview")
    @login_required
    def notifications_preview() -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        rows = db.execute(
            """
            SELECT id, assignment_id, kind, title, message, link_url, is_read, created_at
            FROM notifications
            WHERE user_id = ?
            ORDER BY is_read ASC, created_at DESC, id DESC
            LIMIT 6
            """,
            (user_id,),
        ).fetchall()
        unread = int(
            db.execute(
                "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = ? AND is_read = 0",
                (user_id,),
            ).fetchone()["cnt"]
        )
        return jsonify(
            {
                "unread_count": unread,
                "items": [dict(r) for r in rows],
            }
        )

    @app.route("/notifications/<int:notification_id>/read", methods=["POST"])
    @login_required
    def mark_notification_read(notification_id: int) -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        row = db.execute(
            "SELECT id FROM notifications WHERE id = ? AND user_id = ?",
            (notification_id, user_id),
        ).fetchone()
        if row is None:
            abort(404)

        db.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
            (notification_id, user_id),
        )
        db.commit()
        next_url = request.form.get("next_url", "").strip()
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect(url_for("notifications"))

    @app.route("/notifications/read-all", methods=["POST"])
    @login_required
    def mark_all_notifications_read() -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        db.execute(
            "UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0",
            (user_id,),
        )
        db.commit()
        flash("All notifications marked as read.", "success")
        return redirect(url_for("notifications"))

    # ------------------------------------------------------------------
    # Interactive Monthly Calendar (Feature D)
    # ------------------------------------------------------------------
    @app.route("/calendar")
    @login_required
    def calendar_view() -> Any:
        user_id = g.user["id"]
        today = date.today()
        try:
            year = int(request.args.get("year", today.year))
            month = int(request.args.get("month", today.month))
        except ValueError:
            year, month = today.year, today.month

        if year < 1970 or year > 2100 or month < 1 or month > 12:
            year, month = today.year, today.month

        db = database.get_db()
        rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ?
            ORDER BY CASE a.status WHEN 'Completed' THEN 1 ELSE 0 END ASC,
                     CASE a.priority WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END ASC,
                     a.id ASC
            """,
            (user_id,),
        ).fetchall()

        cal_data = build_calendar_month(rows, year, month, today=today)
        return render_template("calendar.html", cal=cal_data)

    # ------------------------------------------------------------------
    # Progress Analytics & PDF Reports (Features F & I)
    # ------------------------------------------------------------------
    @app.route("/analytics")
    @login_required
    def analytics() -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        data = build_analytics(db, user_id)
        return render_template("analytics.html", analytics=data)

    @app.route("/reports/pdf")
    @login_required
    def export_pdf_report() -> Any:
        user_id = g.user["id"]
        subject_id_raw = request.args.get("subject_id", "").strip()
        today = date.today()
        today_str = today.isoformat()
        db = database.get_db()

        selected_subject = None
        if subject_id_raw:
            try:
                parsed_sid = int(subject_id_raw)
            except ValueError:
                abort(400)
            selected_subject = _get_owned_subject_or_404(parsed_sid, user_id)

        analytics_data = build_analytics(db, user_id, today=today)

        if selected_subject is not None:
            rows = db.execute(
                """
                SELECT a.*, s.subject_name, s.subject_code
                FROM assignments a
                JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
                WHERE a.user_id = ? AND a.subject_id = ?
                ORDER BY a.due_date ASC, a.id ASC
                """,
                (user_id, selected_subject["id"]),
            ).fetchall()
            subject_summary = [
                s for s in analytics_data["subjects"] if s["id"] == selected_subject["id"]
            ]
            s_total = len(rows)
            s_done = sum(1 for r in rows if r["status"] == "Completed")
            s_pending = sum(1 for r in rows if r["status"] == "Pending")
            s_prog = sum(1 for r in rows if r["status"] == "In Progress")
            s_overdue = sum(1 for r in rows if r["due_date"] < today_str and r["status"] != "Completed")
            stats = {
                "total": s_total,
                "pending": s_pending,
                "in_progress": s_prog,
                "completed": s_done,
                "overdue": s_overdue,
                "completion_pct": round((s_done * 100) / s_total) if s_total > 0 else 0,
                "focus_label": format_duration(
                    db.execute(
                        """
                        SELECT COALESCE(SUM(fs.duration_minutes), 0) AS mins
                        FROM focus_sessions fs
                        JOIN assignments a ON a.id = fs.assignment_id
                        WHERE fs.user_id = ? AND fs.mode = 'focus' AND a.subject_id = ?
                        """,
                        (user_id, selected_subject["id"]),
                    ).fetchone()["mins"]
                ),
            }
            report_title = f"Subject Report: {selected_subject['subject_name']}"
            scope_label = (
                f"{selected_subject['subject_name']} ({selected_subject['subject_code']})"
                if selected_subject["subject_code"]
                else selected_subject["subject_name"]
            )
            filename = f"report_{safe_original_filename(selected_subject['subject_name'])}_{today_str}.pdf"
        else:
            rows = db.execute(
                """
                SELECT a.*, s.subject_name, s.subject_code
                FROM assignments a
                JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
                WHERE a.user_id = ?
                ORDER BY a.due_date ASC, a.id ASC
                """,
                (user_id,),
            ).fetchall()
            subject_summary = analytics_data["subjects"]
            stats = analytics_data["stats"]
            report_title = "Overall Assignment Progress Report"
            scope_label = "All Subjects"
            filename = f"assignment_report_{today_str}.pdf"

        assignment_list = [
            {
                "id": r["id"],
                "title": r["title"],
                "subject_name": r["subject_name"],
                "due_date": r["due_date"],
                "priority": r["priority"],
                "status": r["status"],
                "estimated_minutes": r["estimated_minutes"],
                "is_overdue": r["due_date"] < today_str and r["status"] != "Completed",
            }
            for r in rows
        ]

        pdf_bytes = generate_assignment_report_pdf(
            student_name=g.user["name"],
            student_email=g.user["email"],
            report_title=report_title,
            subject_filter_label=scope_label,
            subjects_summary=subject_summary,
            assignments=assignment_list,
            stats=stats,
            generated_on=today,
        )

        return Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    # ------------------------------------------------------------------
    # Study Focus Timer (Feature J)
    # ------------------------------------------------------------------
    @app.route("/focus")
    @login_required
    def focus_timer() -> Any:
        user_id = g.user["id"]
        selected_assignment_id = request.args.get("assignment_id", "").strip()
        db = database.get_db()

        active_assignments = db.execute(
            """
            SELECT a.id, a.title, a.due_date, a.priority, s.subject_name
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ? AND a.status != 'Completed'
            ORDER BY a.due_date ASC, a.id ASC
            """,
            (user_id,),
        ).fetchall()

        sessions = db.execute(
            """
            SELECT fs.*, a.title AS assignment_title, s.subject_name
            FROM focus_sessions fs
            LEFT JOIN assignments a ON a.id = fs.assignment_id AND a.user_id = fs.user_id
            LEFT JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE fs.user_id = ?
            ORDER BY fs.completed_at DESC, fs.id DESC
            LIMIT 20
            """,
            (user_id,),
        ).fetchall()

        totals = db.execute(
            """
            SELECT
                COUNT(*) AS session_count,
                COALESCE(SUM(duration_minutes), 0) AS total_minutes
            FROM focus_sessions
            WHERE user_id = ? AND mode = 'focus'
            """,
            (user_id,),
        ).fetchone()

        return render_template(
            "focus.html",
            active_assignments=active_assignments,
            selected_assignment_id=selected_assignment_id,
            sessions=sessions,
            totals=totals,
        )

    @app.route("/focus/sessions", methods=["POST"])
    @login_required
    def record_focus_session() -> Any:
        user_id = g.user["id"]
        is_json = request.is_json
        payload = request.get_json(silent=True) if is_json else request.form

        if payload is None:
            return jsonify({"error": "Invalid request payload."}), 400

        mode = str(payload.get("mode", "focus")).strip()
        if mode not in ALLOWED_FOCUS_MODES:
            msg = "Invalid timer mode."
            if is_json:
                return jsonify({"error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("focus_timer"))

        try:
            duration_minutes = int(payload.get("duration_minutes", 25))
        except (TypeError, ValueError):
            msg = "Duration must be a whole number of minutes."
            if is_json:
                return jsonify({"error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("focus_timer"))

        if duration_minutes < 1 or duration_minutes > 180:
            msg = "Duration must be between 1 and 180 minutes."
            if is_json:
                return jsonify({"error": msg}), 400
            flash(msg, "error")
            return redirect(url_for("focus_timer"))

        raw_key = str(payload.get("client_session_key", "")).strip()
        if not raw_key or len(raw_key) > 100:
            raw_key = uuid.uuid4().hex

        raw_aid = str(payload.get("assignment_id", "") or "").strip()
        assignment_id: Optional[int] = None
        assignment_title = "General Study"
        if raw_aid:
            try:
                parsed_aid = int(raw_aid)
            except ValueError:
                msg = "Invalid assignment reference."
                if is_json:
                    return jsonify({"error": msg}), 400
                flash(msg, "error")
                return redirect(url_for("focus_timer"))
            row = _get_owned_assignment_or_404(parsed_aid, user_id)
            assignment_id = row["id"]
            assignment_title = row["title"]

        db = database.get_db()
        cursor = db.execute(
            """
            INSERT OR IGNORE INTO focus_sessions
                (user_id, assignment_id, duration_minutes, mode, client_session_key)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, assignment_id, duration_minutes, mode, raw_key),
        )
        duplicate = cursor.rowcount == 0
        if not duplicate and mode == "focus":
            log_activity(
                db,
                user_id,
                "focus_completed",
                "focus",
                f"Completed {duration_minutes}m focus session for '{assignment_title}'.",
                assignment_id,
            )
        db.commit()

        totals = db.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(duration_minutes), 0) AS mins "
            "FROM focus_sessions WHERE user_id = ? AND mode = 'focus'",
            (user_id,),
        ).fetchone()

        if is_json:
            return jsonify(
                {
                    "saved": not duplicate,
                    "duplicate": duplicate,
                    "session_count": int(totals["cnt"]),
                    "total_minutes": int(totals["mins"]),
                    "total_label": format_duration(totals["mins"]),
                }
            ), (200 if duplicate else 201)

        if duplicate:
            flash("Focus session was already recorded.", "success")
        else:
            flash(f"Recorded {duration_minutes}m {mode.replace('_', ' ')} session.", "success")
        return redirect(url_for("focus_timer"))

    @app.route("/focus/sessions/<int:session_id>/delete", methods=["POST"])
    @login_required
    def delete_focus_session(session_id: int) -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        row = db.execute(
            "SELECT id FROM focus_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        ).fetchone()
        if row is None:
            abort(404)
        db.execute(
            "DELETE FROM focus_sessions WHERE id = ? AND user_id = ?",
            (session_id, user_id),
        )
        db.commit()
        flash("Focus session removed.", "success")
        return redirect(url_for("focus_timer"))

    # ------------------------------------------------------------------
    # Workload Analysis (Feature K)
    # ------------------------------------------------------------------
    @app.route("/workload")
    @login_required
    def workload() -> Any:
        user_id = g.user["id"]
        limit_hours_raw = request.args.get("limit_hours", "").strip()
        try:
            limit_hours = float(limit_hours_raw) if limit_hours_raw else app.config["DAILY_WORKLOAD_LIMIT_MINUTES"] / 60.0
            limit_hours = max(1.0, min(16.0, limit_hours))
        except ValueError:
            limit_hours = 4.0

        db = database.get_db()
        rows = db.execute(
            """
            SELECT a.*, s.subject_name, s.subject_code
            FROM assignments a
            JOIN subjects s ON s.id = a.subject_id AND s.user_id = a.user_id
            WHERE a.user_id = ? AND a.status != 'Completed'
            ORDER BY a.due_date ASC, a.id ASC
            """,
            (user_id,),
        ).fetchall()

        data = build_workload(rows, daily_limit_minutes=int(round(limit_hours * 60)))
        return render_template("workload.html", workload=data, limit_hours=limit_hours)

    # ------------------------------------------------------------------
    # Recurring Assignments (Feature L)
    # ------------------------------------------------------------------
    @app.route("/recurring")
    @login_required
    def recurring() -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        rules = db.execute(
            """
            SELECT r.*, s.subject_name, s.subject_code,
                   (SELECT COUNT(*) FROM assignments a WHERE a.recurring_rule_id = r.id AND a.user_id = r.user_id) AS generated_count
            FROM recurring_rules r
            JOIN subjects s ON s.id = r.subject_id AND s.user_id = r.user_id
            WHERE r.user_id = ?
            ORDER BY r.is_active DESC, r.next_due_date ASC, r.id DESC
            """,
            (user_id,),
        ).fetchall()

        edit_rule = None
        edit_id_raw = request.args.get("edit", "").strip()
        if edit_id_raw:
            try:
                edit_rule = _get_owned_rule_or_404(int(edit_id_raw), user_id)
            except ValueError:
                abort(404)

        form_data = {
            "title": edit_rule["title"] if edit_rule else "",
            "description": (edit_rule["description"] or "") if edit_rule else "",
            "subject_id": str(edit_rule["subject_id"]) if edit_rule else "",
            "priority": edit_rule["priority"] if edit_rule else "Medium",
            "estimated_minutes": str(edit_rule["estimated_minutes"]) if edit_rule else "60",
            "frequency": edit_rule["frequency"] if edit_rule else "weekly",
            "interval_value": str(edit_rule["interval_value"]) if edit_rule else "1",
            "start_date": edit_rule["next_due_date"] if edit_rule else date.today().isoformat(),
            "end_date": (edit_rule["end_date"] or "") if edit_rule else "",
        }

        return render_template(
            "recurring.html",
            rules=rules,
            subjects=_get_user_subjects(user_id),
            edit_rule=edit_rule,
            form_data=form_data,
        )

    @app.route("/recurring/add", methods=["POST"])
    @login_required
    def add_recurring_rule() -> Any:
        user_id = g.user["id"]
        form_data = {
            "title": request.form.get("title", "").strip(),
            "description": request.form.get("description", "").strip(),
            "subject_id": request.form.get("subject_id", "").strip(),
            "priority": request.form.get("priority", "Medium").strip(),
            "estimated_minutes": request.form.get("estimated_minutes", "60").strip(),
            "frequency": request.form.get("frequency", "weekly").strip(),
            "interval_value": request.form.get("interval_value", "1").strip(),
            "start_date": request.form.get("start_date", "").strip(),
            "end_date": request.form.get("end_date", "").strip(),
        }
        errors, cleaned = _validate_recurring_form(form_data, user_id)
        if errors or cleaned is None:
            for err in errors:
                flash(err, "error")
            return redirect(url_for("recurring"))

        db = database.get_db()
        cursor = db.execute(
            """
            INSERT INTO recurring_rules
                (user_id, subject_id, title, description, priority, estimated_minutes,
                 frequency, interval_value, start_date, next_due_date, end_date, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                user_id,
                cleaned["subject_id"],
                cleaned["title"],
                cleaned["description"],
                cleaned["priority"],
                cleaned["estimated_minutes"],
                cleaned["frequency"],
                cleaned["interval_value"],
                cleaned["start_date"],
                cleaned["start_date"],
                cleaned["end_date"],
            ),
        )
        log_activity(
            db,
            user_id,
            "recurring_created",
            "recurring",
            f"Created {cleaned['frequency']} recurring rule '{cleaned['title']}'.",
            cursor.lastrowid,
        )
        db.commit()
        created = sync_recurring_assignments(db, user_id)
        flash(
            f"Recurring rule created ({created} assignment{'s' if created != 1 else ''} scheduled).",
            "success",
        )
        return redirect(url_for("recurring"))

    @app.route("/recurring/edit/<int:rule_id>", methods=["POST"])
    @login_required
    def edit_recurring_rule(rule_id: int) -> Any:
        user_id = g.user["id"]
        _get_owned_rule_or_404(rule_id, user_id)
        form_data = {
            "title": request.form.get("title", "").strip(),
            "description": request.form.get("description", "").strip(),
            "subject_id": request.form.get("subject_id", "").strip(),
            "priority": request.form.get("priority", "Medium").strip(),
            "estimated_minutes": request.form.get("estimated_minutes", "60").strip(),
            "frequency": request.form.get("frequency", "weekly").strip(),
            "interval_value": request.form.get("interval_value", "1").strip(),
            "start_date": request.form.get("start_date", "").strip(),
            "end_date": request.form.get("end_date", "").strip(),
        }
        errors, cleaned = _validate_recurring_form(form_data, user_id)
        if errors or cleaned is None:
            for err in errors:
                flash(err, "error")
            return redirect(url_for("recurring", edit=rule_id))

        db = database.get_db()
        db.execute(
            """
            UPDATE recurring_rules
            SET subject_id = ?, title = ?, description = ?, priority = ?,
                estimated_minutes = ?, frequency = ?, interval_value = ?,
                next_due_date = ?, end_date = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (
                cleaned["subject_id"],
                cleaned["title"],
                cleaned["description"],
                cleaned["priority"],
                cleaned["estimated_minutes"],
                cleaned["frequency"],
                cleaned["interval_value"],
                cleaned["start_date"],
                cleaned["end_date"],
                rule_id,
                user_id,
            ),
        )
        log_activity(
            db,
            user_id,
            "recurring_updated",
            "recurring",
            f"Updated recurring rule '{cleaned['title']}'.",
            rule_id,
        )
        db.commit()
        sync_recurring_assignments(db, user_id)
        flash("Recurring rule updated.", "success")
        return redirect(url_for("recurring"))

    @app.route("/recurring/toggle/<int:rule_id>", methods=["POST"])
    @login_required
    def toggle_recurring_rule(rule_id: int) -> Any:
        user_id = g.user["id"]
        rule = _get_owned_rule_or_404(rule_id, user_id)
        new_active = 0 if rule["is_active"] else 1

        db = database.get_db()
        db.execute(
            "UPDATE recurring_rules SET is_active = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND user_id = ?",
            (new_active, rule_id, user_id),
        )
        status_word = "enabled" if new_active else "paused"
        log_activity(
            db,
            user_id,
            "recurring_updated",
            "recurring",
            f"{status_word.capitalize()} recurring rule '{rule['title']}'.",
            rule_id,
        )
        db.commit()
        if new_active:
            sync_recurring_assignments(db, user_id)
        flash(f"Recurring rule {status_word}.", "success")
        return redirect(url_for("recurring"))

    @app.route("/recurring/delete/<int:rule_id>", methods=["POST"])
    @login_required
    def delete_recurring_rule(rule_id: int) -> Any:
        user_id = g.user["id"]
        rule = _get_owned_rule_or_404(rule_id, user_id)
        db = database.get_db()
        db.execute(
            "DELETE FROM recurring_rules WHERE id = ? AND user_id = ?",
            (rule_id, user_id),
        )
        log_activity(
            db,
            user_id,
            "recurring_deleted",
            "recurring",
            f"Deleted recurring rule '{rule['title']}' (existing assignments preserved).",
            rule_id,
        )
        db.commit()
        flash("Recurring rule deleted. Existing generated assignments were kept.", "success")
        return redirect(url_for("recurring"))

    # ------------------------------------------------------------------
    # Activity History (Feature M)
    # ------------------------------------------------------------------
    @app.route("/activity")
    @login_required
    def activity_history() -> Any:
        user_id = g.user["id"]
        entity_filter = request.args.get("type", "").strip()
        allowed_types = ("assignment", "subject", "subtask", "attachment", "focus", "recurring", "account")
        db = database.get_db()

        if entity_filter in allowed_types:
            rows = db.execute(
                """
                SELECT * FROM activity_logs
                WHERE user_id = ? AND entity_type = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 150
                """,
                (user_id, entity_filter),
            ).fetchall()
        else:
            entity_filter = ""
            rows = db.execute(
                """
                SELECT * FROM activity_logs
                WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT 150
                """,
                (user_id,),
            ).fetchall()

        return render_template(
            "activity.html",
            logs=rows,
            entity_filter=entity_filter,
            allowed_types=allowed_types,
        )

    @app.route("/activity/recent")
    @login_required
    def recent_activity_json() -> Any:
        user_id = g.user["id"]
        db = database.get_db()
        rows = db.execute(
            """
            SELECT action, entity_type, entity_id, description, created_at
            FROM activity_logs
            WHERE user_id = ?
            ORDER BY created_at DESC, id DESC
            LIMIT 6
            """,
            (user_id,),
        ).fetchall()
        return jsonify({"items": [dict(r) for r in rows]})

    # ------------------------------------------------------------------
    # Error handlers
    # ------------------------------------------------------------------
    @app.errorhandler(400)
    def bad_request(error: Any) -> Any:
        return (
            render_template(
                "500.html",
                error_title="400 — Bad Request",
                error_message="Your request could not be verified. Please refresh the page and try again.",
            ),
            400,
        )

    @app.errorhandler(403)
    def forbidden(error: Any) -> Any:
        return (
            render_template(
                "403.html",
                error_title="403 — Access Denied",
                error_message="You do not have permission to access this resource.",
            ),
            403,
        )

    @app.errorhandler(404)
    def not_found(error: Any) -> Any:
        return render_template("404.html"), 404

    @app.errorhandler(413)
    def request_too_large(error: Any) -> Any:
        mb = app.config.get("MAX_UPLOAD_MB", 20)
        flash(f"Uploaded file is too large. Maximum allowed size is {mb} MB.", "error")
        if request.referrer and request.referrer.startswith(request.host_url):
            return redirect(request.referrer)
        return (
            render_template(
                "500.html",
                error_title="413 — File Too Large",
                error_message=f"Uploaded file exceeds the {mb} MB limit. Please upload a smaller file.",
            ),
            413,
        )

    @app.errorhandler(429)
    def too_many_requests(error: Any) -> Any:
        return (
            render_template(
                "500.html",
                error_title="429 — Too Many Requests",
                error_message="Too many requests received. Please pause briefly and try again.",
            ),
            429,
        )

    @app.errorhandler(500)
    def internal_error(error: Any) -> Any:
        return (
            render_template(
                "500.html",
                error_title="500 — Internal Server Error",
                error_message="Something went wrong on our side. Please try again.",
            ),
            500,
        )

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=app.config.get("DEBUG", False))
