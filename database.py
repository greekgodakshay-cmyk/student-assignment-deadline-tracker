import sqlite3
from pathlib import Path
from typing import Optional

from flask import Flask, current_app, g

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "schema.sql"


def get_connection(database_path: str) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled and Row factory set."""
    db_file = Path(database_path)
    if str(database_path) != ":memory:":
        db_file.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db() -> sqlite3.Connection:
    """Return the per-request SQLite connection stored on Flask's g object."""
    if "db" not in g:
        g.db = get_connection(current_app.config["DATABASE_PATH"])
    return g.db


def close_db(exception: Optional[BaseException] = None) -> None:
    """Close the per-request database connection at app context teardown."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db(app: Flask) -> None:
    """Ensure the database directory exists and initialize missing schema tables."""
    database_path = app.config["DATABASE_PATH"]
    conn = get_connection(database_path)
    try:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)
        conn.commit()
    finally:
        conn.close()


def init_app(app: Flask) -> None:
    """Register teardown handler and initialize the schema on startup."""
    app.teardown_appcontext(close_db)
    init_db(app)
