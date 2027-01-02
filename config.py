import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _clean_env(name: str, default: str = "") -> str:
    """Return environment variable value, treating bracket placeholders as unset."""
    value = os.environ.get(name, "").strip()
    if not value or value.startswith("["):
        return default
    return value


def _resolve_secret_key() -> str:
    secret = _clean_env("SECRET_KEY")
    if not secret:
        print(
            "WARNING: SECRET_KEY is missing or uses a placeholder. "
            "Using an ephemeral key for this process (sessions will reset on restart)."
        )
        return secrets.token_hex(32)
    return secret


def _resolve_database_path() -> str:
    raw_path = _clean_env("DATABASE_PATH", "instance/assignments.db")
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


def _resolve_upload_folder() -> str:
    raw_path = _clean_env("UPLOAD_FOLDER", "instance/uploads")
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


def _resolve_submissions_folder() -> str:
    raw_path = _clean_env("SUBMISSIONS_FOLDER", "instance/submissions")
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


def _resolve_materials_folder() -> str:
    raw_path = _clean_env("MATERIALS_FOLDER", "instance/materials")
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


def _resolve_backup_folder() -> str:
    raw_path = _clean_env("BACKUP_FOLDER", "instance/backups")
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


ALLOWED_ATTACHMENT_EXTENSIONS = frozenset(
    {
        "pdf",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "txt",
        "md",
        "csv",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "zip",
    }
)

# Official academic submission formats (macros strictly disallowed)
ALLOWED_SUBMISSION_EXTENSIONS = frozenset({"pdf", "docx", "txt", "pptx", "xlsx"})

# Public student registration blocked domain suffixes (case-insensitive)
BLOCKED_EMAIL_SUFFIXES = (".gov.in", ".ac.in", ".co.in", ".gov", ".in")


class Config:
    """Application configuration loaded from environment variables."""

    # Single place to rename "Sign In" everywhere in the UI (restart server after editing)
    AUTH_LABEL = "Sign In"
    APP_VERSION = "3.0.0"

    SECRET_KEY = _resolve_secret_key()
    DATABASE_PATH = _resolve_database_path()
    UPLOAD_FOLDER = _resolve_upload_folder()
    SUBMISSIONS_FOLDER = _resolve_submissions_folder()
    MATERIALS_FOLDER = _resolve_materials_folder()
    BACKUP_FOLDER = _resolve_backup_folder()
    MAX_BACKUPS_RETAINED = int(_clean_env("MAX_BACKUPS_RETAINED", "20"))

    # Configurable max upload size (default 20 MB per file for official submissions)
    MAX_CONTENT_LENGTH = int(_clean_env("MAX_UPLOAD_MB", "20")) * 1024 * 1024
    MAX_UPLOAD_MB = int(_clean_env("MAX_UPLOAD_MB", "20"))
    ALLOWED_ATTACHMENT_EXTENSIONS = ALLOWED_ATTACHMENT_EXTENSIONS
    ALLOWED_SUBMISSION_EXTENSIONS = ALLOWED_SUBMISSION_EXTENSIONS

    DAILY_WORKLOAD_LIMIT_MINUTES = 240  # 4 hours/day default overload threshold
    TIMEZONE = _clean_env("APP_TIMEZONE", "Asia/Kolkata")
    DEBUG = _clean_env("FLASK_DEBUG", "0").lower() in {"1", "true", "yes"}

    # Hardened session configuration appropriate for localhost & institutional demos
    SESSION_COOKIE_NAME = "sat_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _clean_env("SESSION_COOKIE_SECURE", "0").lower() in {
        "1",
        "true",
        "yes",
    }
    PERMANENT_SESSION_LIFETIME = timedelta(hours=int(_clean_env("SESSION_LIFETIME_HOURS", "12")))
    SESSION_IDLE_TIMEOUT_MINUTES = int(_clean_env("SESSION_IDLE_TIMEOUT_MINUTES", "60"))
    SESSION_ABSOLUTE_TIMEOUT_HOURS = int(_clean_env("SESSION_ABSOLUTE_TIMEOUT_HOURS", "12"))
    SESSION_REFRESH_EACH_REQUEST = False  # we manage sliding idle timestamp explicitly

    # Rate limiting (traffic resilience & brute-force protection)
    LOGIN_RATE_LIMIT_MAX = int(_clean_env("LOGIN_RATE_LIMIT_MAX", "10"))
    LOGIN_RATE_LIMIT_WINDOW_SEC = int(_clean_env("LOGIN_RATE_LIMIT_WINDOW_SEC", "300"))
    REGISTER_RATE_LIMIT_MAX = int(_clean_env("REGISTER_RATE_LIMIT_MAX", "10"))
    REGISTER_RATE_LIMIT_WINDOW_SEC = int(_clean_env("REGISTER_RATE_LIMIT_WINDOW_SEC", "600"))
    GLOBAL_RATE_LIMIT_MAX = int(_clean_env("GLOBAL_RATE_LIMIT_MAX", "240"))
    GLOBAL_RATE_LIMIT_WINDOW_SEC = int(_clean_env("GLOBAL_RATE_LIMIT_WINDOW_SEC", "60"))
    RATE_LIMIT_ENABLED = _clean_env("RATE_LIMIT_ENABLED", "1").lower() in {"1", "true", "yes"}

    # Production WSGI (Waitress) concurrency settings
    HOST = _clean_env("HOST", "127.0.0.1")
    PORT = int(_clean_env("PORT", "5000"))
    WAITRESS_THREADS = int(_clean_env("WAITRESS_THREADS", "16"))
    WAITRESS_CONNECTION_LIMIT = int(_clean_env("WAITRESS_CONNECTION_LIMIT", "200"))
    WAITRESS_BACKLOG = int(_clean_env("WAITRESS_BACKLOG", "256"))
