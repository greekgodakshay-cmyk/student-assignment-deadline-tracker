from datetime import date, timedelta
import sqlite3

import pytest

from database import get_connection
from tests.conftest import extract_csrf


def test_homepage_and_error_status_codes(app, client, auth_client):
    # Homepage redirects to /login when logged out
    res_anon = client.get("/")
    assert res_anon.status_code == 302
    assert "/login" in res_anon.headers["Location"]

    # Login and Register pages return 200 OK
    res_login = client.get("/login")
    assert res_login.status_code == 200
    assert "Student Sign In" in res_login.get_data(as_text=True)

    res_reg = client.get("/register")
    assert res_reg.status_code == 200
    assert "Create Student Account" in res_reg.get_data(as_text=True)

    # Unknown route returns 404 Page Not Found
    res_404 = client.get("/does-not-exist")
    assert res_404.status_code == 404
    assert "Page Not Found" in res_404.get_data(as_text=True)

    # Authenticated homepage redirects to /dashboard and dashboard loads 200 OK
    authed, _ = auth_client
    res_home_auth = authed.get("/")
    assert res_home_auth.status_code == 302
    assert "/dashboard" in res_home_auth.headers["Location"]
    assert authed.get("/dashboard").status_code == 200


def test_dashboard_summary_counts_and_sort_options(auth_client):
    client, token = auth_client
    client.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": "SE", "subject_code": "CS501"},
        follow_redirects=True,
    )

    today = date.today()
    rows = [
        ("Overdue Task", (today - timedelta(days=3)).isoformat(), "High", "Pending"),
        ("Work In Progress", (today + timedelta(days=1)).isoformat(), "Medium", "In Progress"),
        ("Done Task", (today + timedelta(days=2)).isoformat(), "Low", "Completed"),
    ]
    for title, due, prio, status in rows:
        client.post(
            "/assignments/add",
            data={
                "csrf_token": token,
                "title": title,
                "description": "Count verification",
                "subject_id": "1",
                "due_date": due,
                "priority": prio,
                "status": status,
            },
            follow_redirects=True,
        )

    dash_html = client.get("/dashboard").get_data(as_text=True)
    assert "1 of 3 completed (33%)" in dash_html
    assert "1 overdue" in dash_html

    for sort_key in ("due_asc", "priority", "status", "newest"):
        res_sort = client.get(f"/assignments?sort={sort_key}")
        assert res_sort.status_code == 200
        assert "Assignment List (3)" in res_sort.get_data(as_text=True)


def test_password_hashed_and_foreign_keys_enforced(auth_client, db_path: str):
    client, token = auth_client
    client.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": "Operating Systems", "subject_code": "CS502"},
        follow_redirects=True,
    )
    client.post(
        "/assignments/add",
        data={
            "csrf_token": token,
            "title": "Scheduler Lab",
            "description": "",
            "subject_id": "1",
            "due_date": date.today().isoformat(),
            "priority": "Medium",
            "status": "Pending",
        },
        follow_redirects=True,
    )

    conn = get_connection(db_path)
    try:
        fk_enabled = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk_enabled == 1

        user_row = conn.execute("SELECT email, password_hash FROM users WHERE id = 1").fetchone()
        assert user_row is not None
        assert user_row["password_hash"] != "StrongPass@123"
        assert user_row["password_hash"].startswith(("$argon2id$", "scrypt:", "pbkdf2:"))

        # Deleting a referenced subject violates ON DELETE RESTRICT
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM subjects WHERE id = 1")
            conn.commit()
        conn.rollback()

        # Inserting an assignment with a nonexistent subject_id violates FK constraint
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO assignments (user_id, subject_id, title, due_date, priority, status)
                VALUES (1, 9999, 'Orphan', '2026-12-31', 'Low', 'Pending')
                """
            )
            conn.commit()
        conn.rollback()
    finally:
        conn.close()


def test_sql_injection_attempts_safely_handled(client, auth_client):
    # Login SQL injection attempt must fail without authenticating
    login_csrf = extract_csrf(client.get("/login").get_data(as_text=True))
    res_sqli_login = client.post(
        "/login",
        data={
            "csrf_token": login_csrf,
            "email": "' OR '1'='1",
            "password": "' OR '1'='1",
        },
        follow_redirects=True,
    )
    assert "Invalid email or password." in res_sqli_login.get_data(as_text=True)

    # Search SQL injection payload must not leak records or raise DB errors
    authed, token = auth_client
    authed.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": "Networks", "subject_code": "CS503"},
        follow_redirects=True,
    )
    authed.post(
        "/assignments/add",
        data={
            "csrf_token": token,
            "title": "TCP Lab",
            "description": "Regular assignment",
            "subject_id": "1",
            "due_date": date.today().isoformat(),
            "priority": "Medium",
            "status": "Pending",
        },
        follow_redirects=True,
    )

    res_sqli_search = authed.get("/assignments?q=' OR 1=1 --")
    assert res_sqli_search.status_code == 200
    assert "Assignment List (0)" in res_sqli_search.get_data(as_text=True)


def test_session_cookie_flags_and_unauthenticated_post_blocked(app, client):
    assert app.config["SESSION_COOKIE_HTTPONLY"] is True
    assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"

    res_page = client.get("/login")
    csrf = extract_csrf(res_page.get_data(as_text=True))
    res_post = client.post(
        "/subjects/add",
        data={"csrf_token": csrf, "subject_name": "Unauthorized", "subject_code": "X00"},
    )
    assert res_post.status_code == 302
    assert "/login" in res_post.headers["Location"]
