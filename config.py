import os
import secrets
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


class Config:
    """Application configuration loaded from environment variables."""

    SECRET_KEY = _resolve_secret_key()
    DATABASE_PATH = _resolve_database_path()
    DEBUG = _clean_env("FLASK_DEBUG", "0").lower() in {"1", "true", "yes"}

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _clean_env("SESSION_COOKIE_SECURE", "0").lower() in {
        "1",
        "true",
        "yes",
    }
