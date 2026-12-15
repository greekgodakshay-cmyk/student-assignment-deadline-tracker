import hmac
import re
import secrets
import sqlite3
from datetime import date, timedelta
from functools import wraps
from typing import Any, Callable, Optional

from flask import (
    Flask,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import database
from config import Config

ALLOWED_PRIORITIES = ("Low", "Medium", "High")
ALLOWED_STATUSES = ("Pending", "In Progress", "Completed")
EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

SORT_OPTIONS = {
    "due_asc": (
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

    def get_csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    @app.context_processor
    def inject_template_globals() -> dict[str, Any]:
        return {
            "csrf_token": get_csrf_token,
            "current_user": getattr(g, "user", None),
            "today_iso": date.today().isoformat(),
            "allowed_priorities": ALLOWED_PRIORITIES,
            "allowed_statuses": ALLOWED_STATUSES,
        }

    @app.before_request
    def load_user_and_verify_csrf() -> None:
        user_id = session.get("user_id")
        g.user = None
        if user_id is not None:
            db = database.get_db()
            user = db.execute(
                "SELECT id, name, email, created_at FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if user is None:
                session.clear()
            else:
                g.user = user

        if request.method == "POST":
            session_token = session.get("_csrf_token")
            submitted_token = request.form.get("csrf_token", "")
            if (
                not session_token
                or not submitted_token
                or not hmac.compare_digest(str(session_token), str(submitted_token))
            ):
                abort(400)

    def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(view)
        def wrapped_view(*args: Any, **kwargs: Any) -> Any:
            if g.user is None:
                flash("Please log in to continue.", "error")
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

        if errors:
            return errors, None

        return [], {
            "title": title,
            "description": description or None,
            "subject_id": parsed_subject_id,
            "due_date": due_date_raw,
            "priority": priority,
            "status": status,
        }

    @app.route("/")
    def index() -> Any:
        if g.user is not None:
            return redirect(url_for("dashboard"))
        return redirect(url_for("login"))

    @app.route("/register", methods=["GET", "POST"])
    def register() -> Any:
        if g.user is not None:
            return redirect(url_for("dashboard"))

        form_data = {"name": "", "email": ""}
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            form_data = {"name": name, "email": email}

            errors: list[str] = []
            if not name:
                errors.append("Full name is required.")
            elif len(name) > 100:
                errors.append("Full name must be at most 100 characters.")

            if not email:
                errors.append("Email address is required.")
            elif not EMAIL_REGEX.match(email):
                errors.append("Please enter a valid email address.")

            if len(password) < 8:
                errors.append("Password must be at least 8 characters long.")
            elif password != confirm_password:
                errors.append("Passwords do not match.")

            db = database.get_db()
            if not errors:
                existing = db.execute(
                    "SELECT id FROM users WHERE email = ?",
                    (email,),
                ).fetchone()
                if existing is not None:
                    errors.append("An account with this email already exists.")

            if errors:
                for err in errors:
                    flash(err, "error")
                return render_template("register.html", form_data=form_data)

            password_hash = generate_password_hash(password)
            try:
                db.execute(
                    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                    (name, email, password_hash),
                )
                db.commit()
            except sqlite3.IntegrityError:
                flash("An account with this email already exists.", "error")
                return render_template("register.html", form_data=form_data)

            flash("Registration successful! Please log in.", "success")
            return redirect(url_for("login"))

        return render_template("register.html", form_data=form_data)

    @app.route("/login", methods=["GET", "POST"])
    def login() -> Any:
        if g.user is not None:
            return redirect(url_for("dashboard"))

        form_data = {"email": ""}
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")
            form_data = {"email": email}

            if not email or not password:
                flash("Invalid email or password.", "error")
                return render_template("login.html", form_data=form_data)

            db = database.get_db()
            user = db.execute(
                "SELECT id, name, email, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()

            if user is None or not check_password_hash(user["password_hash"], password):
                flash("Invalid email or password.", "error")
                return render_template("login.html", form_data=form_data)

            session.clear()
            session["user_id"] = user["id"]
            session["_csrf_token"] = secrets.token_urlsafe(32)
            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(url_for("dashboard"))

        return render_template("login.html", form_data=form_data)

    @app.route("/logout", methods=["POST"])
    @login_required
    def logout() -> Any:
        session.clear()
        flash("You have been logged out.", "success")
        return redirect(url_for("login"))

    @app.route("/dashboard")
    @login_required
    def dashboard() -> Any:
        db = database.get_db()
        user_id = g.user["id"]
        today = date.today()
        today_str = today.isoformat()
        week_end_str = (today + timedelta(days=7)).isoformat()

        stats_row = db.execute(
            """
            SELECT
                COUNT(*) AS total,
                COALESCE(SUM(CASE WHEN status = 'Pending' THEN 1 ELSE 0 END), 0) AS pending,
                COALESCE(SUM(CASE WHEN status = 'In Progress' THEN 1 ELSE 0 END), 0) AS in_progress,
                COALESCE(SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END), 0) AS completed,
                COALESCE(SUM(CASE WHEN due_date < ? AND status != 'Completed' THEN 1 ELSE 0 END), 0) AS overdue
            FROM assignments
            WHERE user_id = ?
            """,
            (today_str, user_id),
        ).fetchone()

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

        return render_template(
            "dashboard.html",
            stats=stats_row,
            upcoming=upcoming,
            overdue_items=overdue_items,
        )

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
            db.execute(
                "INSERT INTO subjects (user_id, subject_name, subject_code) VALUES (?, ?, ?)",
                (user_id, subject_name, subject_code or None),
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
        _get_owned_subject_or_404(subject_id, user_id)

        db = database.get_db()
        count_row = db.execute(
            "SELECT COUNT(*) AS cnt FROM assignments WHERE subject_id = ? AND user_id = ?",
            (subject_id, user_id),
        ).fetchone()
        if count_row["cnt"] > 0:
            flash("Delete or reassign its assignments first.", "error")
            return redirect(url_for("subjects"))

        try:
            db.execute(
                "DELETE FROM subjects WHERE id = ? AND user_id = ?",
                (subject_id, user_id),
            )
            db.commit()
        except sqlite3.IntegrityError:
            flash("Delete or reassign its assignments first.", "error")
            return redirect(url_for("subjects"))

        flash("Subject deleted.", "success")
        return redirect(url_for("subjects"))

    @app.route("/assignments")
    @login_required
    def assignments() -> Any:
        user_id = g.user["id"]
        today_str = date.today().isoformat()

        q = request.args.get("q", "").strip()
        subject_filter = request.args.get("subject_id", "").strip()
        status_filter = request.args.get("status", "").strip()
        priority_filter = request.args.get("priority", "").strip()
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
                "(a.title LIKE ? ESCAPE '\\' OR COALESCE(a.description, '') LIKE ? ESCAPE '\\')"
            )
            params.extend([like_pattern, like_pattern])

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

        if overdue_only:
            conditions.append("a.due_date < ? AND a.status != 'Completed'")
            params.append(today_str)

        where_clause = " AND ".join(conditions)
        order_clause = SORT_OPTIONS[sort_key]

        db = database.get_db()
        rows = db.execute(
            f"""
            SELECT a.*, s.subject_name, s.subject_code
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
                    "is_overdue": is_overdue,
                }
            )

        return render_template(
            "assignments.html",
            assignments=assignment_items,
            subjects=_get_user_subjects(user_id),
            filters={
                "q": q,
                "subject_id": subject_filter,
                "status": status_filter,
                "priority": priority_filter,
                "overdue": overdue_only,
                "sort": sort_key,
            },
        )

    @app.route("/assignments/add", methods=["GET", "POST"])
    @login_required
    def add_assignment() -> Any:
        user_id = g.user["id"]
        subject_list = _get_user_subjects(user_id)
        form_data = {
            "title": "",
            "description": "",
            "subject_id": "",
            "due_date": date.today().isoformat(),
            "priority": "Medium",
            "status": "Pending",
        }

        if request.method == "POST":
            form_data = {
                "title": request.form.get("title", "").strip(),
                "description": request.form.get("description", "").strip(),
                "subject_id": request.form.get("subject_id", "").strip(),
                "due_date": request.form.get("due_date", "").strip(),
                "priority": request.form.get("priority", "Medium").strip(),
                "status": request.form.get("status", "Pending").strip(),
            }
            errors, cleaned = _validate_assignment_form(form_data, user_id)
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
            db.execute(
                """
                INSERT INTO assignments
                    (user_id, subject_id, title, description, due_date, priority, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    cleaned["subject_id"],
                    cleaned["title"],
                    cleaned["description"],
                    cleaned["due_date"],
                    cleaned["priority"],
                    cleaned["status"],
                ),
            )
            db.commit()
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
        }

        if request.method == "POST":
            form_data = {
                "title": request.form.get("title", "").strip(),
                "description": request.form.get("description", "").strip(),
                "subject_id": request.form.get("subject_id", "").strip(),
                "due_date": request.form.get("due_date", "").strip(),
                "priority": request.form.get("priority", "").strip(),
                "status": request.form.get("status", "").strip(),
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
            db.execute(
                """
                UPDATE assignments
                SET subject_id = ?, title = ?, description = ?, due_date = ?,
                    priority = ?, status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                """,
                (
                    cleaned["subject_id"],
                    cleaned["title"],
                    cleaned["description"],
                    cleaned["due_date"],
                    cleaned["priority"],
                    cleaned["status"],
                    assignment_id,
                    user_id,
                ),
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
        _get_owned_assignment_or_404(assignment_id, user_id)

        db = database.get_db()
        db.execute(
            "DELETE FROM assignments WHERE id = ? AND user_id = ?",
            (assignment_id, user_id),
        )
        db.commit()
        flash("Assignment deleted.", "success")
        return redirect(url_for("assignments"))

    @app.route("/assignments/status/<int:assignment_id>", methods=["POST"])
    @login_required
    def update_assignment_status(assignment_id: int) -> Any:
        user_id = g.user["id"]
        _get_owned_assignment_or_404(assignment_id, user_id)

        new_status = request.form.get("status", "").strip()
        if new_status not in ALLOWED_STATUSES:
            flash("Invalid assignment status.", "error")
            return redirect(url_for("assignments"))

        db = database.get_db()
        db.execute(
            "UPDATE assignments SET status = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND user_id = ?",
            (new_status, assignment_id, user_id),
        )
        db.commit()
        flash(f"Assignment marked as {new_status}.", "success")

        return_to = request.form.get("return_to", "assignments").strip()
        if return_to == "dashboard":
            return redirect(url_for("dashboard"))
        if return_to == "deadlines":
            return redirect(url_for("deadlines"))
        return redirect(url_for("assignments"))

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

    @app.errorhandler(404)
    def not_found(error: Any) -> Any:
        return render_template("404.html"), 404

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
