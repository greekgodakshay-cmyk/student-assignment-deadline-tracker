import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app import create_app


def extract_csrf(html: str) -> str:
    """Extract the hidden CSRF token from an HTML form."""
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match is not None, "Expected csrf_token hidden input in HTML response"
    return match.group(1)


@pytest.fixture()
def db_path(tmp_path: Path) -> str:
    """Provide an isolated temporary SQLite database file path per test."""
    return str(tmp_path / "test_assignments.db")


@pytest.fixture()
def app(db_path: str, tmp_path: Path):
    """Create a Flask test app backed by a temporary SQLite database and uploads dir."""
    test_app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "UPLOAD_FOLDER": str(tmp_path / "uploads"),
            "SUBMISSIONS_FOLDER": str(tmp_path / "submissions"),
            "MATERIALS_FOLDER": str(tmp_path / "materials"),
            "BACKUP_FOLDER": str(tmp_path / "backups"),
            "SECRET_KEY": "pytest-secret-key-for-tests",
            "SESSION_COOKIE_SECURE": False,
            "DEBUG": False,
        }
    )
    return test_app


@pytest.fixture()
def client(app):
    """Return a Flask test client."""
    return app.test_client()


def register_user(client, name: str, email: str, password: str) -> None:
    """Register a user via the /register endpoint."""
    resp = client.get("/register")
    token = extract_csrf(resp.get_data(as_text=True))
    res = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": name,
            "email": email,
            "password": password,
            "confirm_password": password,
        },
        follow_redirects=False,
    )
    assert res.status_code == 302


def login_user(client, email: str, password: str) -> str:
    """Log in a user via /login and return the active CSRF token."""
    resp = client.get("/login")
    token = extract_csrf(resp.get_data(as_text=True))
    res = client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": email,
            "password": password,
        },
        follow_redirects=True,
    )
    assert res.status_code == 200
    return extract_csrf(res.get_data(as_text=True))


@pytest.fixture()
def auth_client(app):
    """Register and log in a primary student user and return (client, csrf_token)."""
    c = app.test_client()
    register_user(c, "Alice Student", "alice@example.com", "Password@123")
    token = login_user(c, "alice@example.com", "Password@123")
    return c, token


@pytest.fixture()
def second_auth_client(app):
    """Register and log in a second student user for ownership isolation tests."""
    c = app.test_client()
    register_user(c, "Bob Student", "bob@example.com", "Password@456")
    token = login_user(c, "bob@example.com", "Password@456")
    return c, token
