"""Centralized Role-Based Access Control (RBAC) decorators and policy checks.

Server-side authorization is enforced on every protected endpoint independently.
"""

from functools import wraps
from typing import Any, Callable

from flask import abort, flash, g, jsonify, redirect, request, url_for


def _wants_json() -> bool:
    return (
        request.accept_mimetypes.best == "application/json"
        and not request.accept_mimetypes.accept_html
    ) or request.path.endswith("/json") or request.is_json


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated, active user session."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.get("user") is None:
            if _wants_json():
                return jsonify({"error": "Authentication required."}), 401
            flash("Please sign in to continue.", "error")
            return redirect(url_for("login"))
        if not int(g.user["is_active"] if "is_active" in g.user.keys() else 1):
            if _wants_json():
                return jsonify({"error": "Account disabled."}), 403
            flash("Your account has been deactivated. Contact your mentor.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated ADMIN / Mentor user. Students receive 403."""
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.get("user") is None:
            if _wants_json():
                return jsonify({"error": "Authentication required."}), 401
            flash("Please sign in to continue.", "error")
            return redirect(url_for("login"))
        role = (g.user["role"] or "STUDENT").upper()
        if role != "ADMIN":
            if _wants_json():
                return jsonify({"error": "Administrator access required."}), 403
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def student_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Require an authenticated STUDENT user.

    Used strictly on student-only routes including the Personal Budget tracker
    so administrator academic permissions NEVER grant access to student finances.
    """
    @wraps(view)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        if g.get("user") is None:
            if _wants_json():
                return jsonify({"error": "Authentication required."}), 401
            flash("Please sign in to continue.", "error")
            return redirect(url_for("login"))
        role = (g.user["role"] or "STUDENT").upper()
        if role != "STUDENT":
            if _wants_json():
                return jsonify({"error": "This feature is reserved for student accounts only."}), 403
            abort(403)
        return view(*args, **kwargs)

    return wrapped


def is_admin(user: Any) -> bool:
    return user is not None and (user["role"] or "").upper() == "ADMIN"


def is_student(user: Any) -> bool:
    return user is not None and (user["role"] or "").upper() == "STUDENT"
