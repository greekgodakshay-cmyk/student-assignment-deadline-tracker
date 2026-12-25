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


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    """Return existing column names for a given SQLite table."""
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def migrate_db(conn: sqlite3.Connection) -> None:
    """Run safe, idempotent, non-destructive migrations on existing databases."""
    assignment_cols = _table_columns(conn, "assignments")

    if "estimated_minutes" not in assignment_cols:
        conn.execute(
            "ALTER TABLE assignments ADD COLUMN estimated_minutes INTEGER NOT NULL DEFAULT 60"
        )

    if "completed_at" not in assignment_cols:
        conn.execute("ALTER TABLE assignments ADD COLUMN completed_at DATETIME")

    if "recurring_rule_id" not in assignment_cols:
        conn.execute(
            "ALTER TABLE assignments ADD COLUMN recurring_rule_id INTEGER "
            "REFERENCES recurring_rules (id) ON DELETE SET NULL"
        )

    # Backfill completed_at for previously completed assignments so trends include them.
    conn.execute(
        """
        UPDATE assignments
        SET completed_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
        WHERE status = 'Completed' AND completed_at IS NULL
        """
    )

    # Ensure recurring assignments cannot produce duplicates for the same rule & due date.
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_assignments_recurring_due
        ON assignments (recurring_rule_id, due_date)
        WHERE recurring_rule_id IS NOT NULL
        """
    )


def init_db(app: Flask) -> None:
    """Ensure storage folders exist, initialize tables, and apply safe migrations."""
    database_path = app.config["DATABASE_PATH"]
    upload_folder = app.config.get("UPLOAD_FOLDER")
    if upload_folder:
        Path(upload_folder).mkdir(parents=True, exist_ok=True)

    conn = get_connection(database_path)
    try:
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)
        migrate_db(conn)
        conn.commit()
    finally:
        conn.close()


def init_app(app: Flask) -> None:
    """Register teardown handler and initialize the schema on startup."""
    app.teardown_appcontext(close_db)
    init_db(app)
