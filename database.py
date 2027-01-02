import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from flask import Flask, current_app, g

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "schema.sql"


def get_connection(database_path: str) -> sqlite3.Connection:
    """Open a hardened, concurrency-ready SQLite connection.

    Enables WAL mode, busy_timeout (10s), foreign keys, NORMAL synchronous mode,
    and tuned cache settings for reliable multi-user local/LAN traffic.
    """
    db_file = Path(database_path)
    is_memory = str(database_path) == ":memory:"
    if not is_memory:
        db_file.parent.mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(str(db_file), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -16000")
    if not is_memory:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.OperationalError:
            # Filesystem may disallow WAL in rare setups; keep working safely.
            pass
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
        try:
            if exception is not None:
                db.rollback()
        finally:
            db.close()


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {row["name"] for row in rows}


def _has_migration(conn: sqlite3.Connection, version: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
    ).fetchone()
    return row is not None


def _record_migration(conn: sqlite3.Connection, version: str, description: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (?, ?)",
        (version, description),
    )


def _table_sql(conn: sqlite3.Connection, table_name: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    return (row["sql"] if row and row["sql"] else "")


def migrate_db(conn: sqlite3.Connection, run_promotion: bool = True) -> None:
    """Run safe, idempotent, transaction-safe migrations preserving all legacy data."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    # --- V1.x legacy assignment columns ---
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

    conn.execute(
        """
        UPDATE assignments
        SET completed_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP)
        WHERE status = 'Completed' AND completed_at IS NULL
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_assignments_recurring_due
        ON assignments (recurring_rule_id, due_date)
        WHERE recurring_rule_id IS NOT NULL
        """
    )

    # --- V2.0 migration 001: extend users table ---
    user_cols = _table_columns(conn, "users")
    v2_user_columns = [
        ("role", "TEXT NOT NULL DEFAULT 'STUDENT' CHECK (role IN ('ADMIN', 'STUDENT'))"),
        ("is_active", "INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))"),
        ("usn", "TEXT"),
        ("department", "TEXT"),
        ("semester", "INTEGER"),
        ("section", "TEXT"),
        ("last_login_at", "DATETIME"),
        ("session_version", "INTEGER NOT NULL DEFAULT 1"),
        ("failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("locked_until", "DATETIME"),
        ("updated_at", "DATETIME"),
    ]
    for col_name, col_def in v2_user_columns:
        if col_name not in user_cols:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
    conn.execute(
        "UPDATE users SET updated_at = COALESCE(updated_at, created_at, CURRENT_TIMESTAMP) WHERE updated_at IS NULL"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_single_admin ON users (role) WHERE role = 'ADMIN'"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_usn_unique ON users (UPPER(usn)) WHERE usn IS NOT NULL AND TRIM(usn) != ''"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_users_role_active ON users (role, is_active)"
    )
    _record_migration(conn, "v2_001_users_rbac", "Extend users with role, academic profile, lockout, and session_version")

    # --- V2.0 migration 002: expand notifications table safely preserving rows ---
    notif_sql = _table_sql(conn, "notifications")
    notif_cols = _table_columns(conn, "notifications")
    if notif_sql and ("official_assignment" not in notif_sql or "link_url" not in notif_cols):
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute(
                """
                CREATE TABLE notifications_v2 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    assignment_id INTEGER,
                    kind TEXT NOT NULL CHECK (kind IN (
                        'overdue', 'due_today', 'upcoming',
                        'official_assignment', 'submission', 'evaluation',
                        'revision', 'announcement', 'message', 'deadline_extended', 'enrollment'
                    )),
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    link_url TEXT,
                    is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
                    dedupe_key TEXT NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
                    FOREIGN KEY (assignment_id) REFERENCES assignments (id) ON DELETE CASCADE,
                    UNIQUE (user_id, dedupe_key)
                )
                """
            )
            conn.execute(
                """
                INSERT INTO notifications_v2
                    (id, user_id, assignment_id, kind, title, message, link_url, is_read, dedupe_key, created_at)
                SELECT
                    id, user_id, assignment_id, kind, title, message, NULL, is_read, dedupe_key, created_at
                FROM notifications
                """
            )
            conn.execute("DROP TABLE notifications")
            conn.execute("ALTER TABLE notifications_v2 RENAME TO notifications")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_notifications_user_read "
                "ON notifications (user_id, is_read, created_at)"
            )
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
        _record_migration(conn, "v2_002_notifications_expand", "Expand notifications kinds and add link_url preserving existing rows")

    # --- V2.0 migration 003: promote unambiguous existing Akshay Aravind account to ADMIN ---
    if run_promotion and not _has_migration(conn, "v2_003_promote_akshay_admin"):
        existing_admin = conn.execute(
            "SELECT id FROM users WHERE role = 'ADMIN'"
        ).fetchall()
        if not existing_admin:
            candidates = conn.execute(
                """
                SELECT id, name, email FROM users
                WHERE LOWER(name) LIKE '%akshay%'
                  AND LOWER(name) LIKE '%aravind%'
                ORDER BY id ASC
                """
            ).fetchall()
            if len(candidates) == 1:
                admin_id = candidates[0]["id"]
                conn.execute(
                    "UPDATE users SET role = 'ADMIN', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (admin_id,),
                )
                conn.execute(
                    """
                    INSERT INTO audit_logs (actor_id, actor_role, action, entity_type, entity_id, summary)
                    VALUES (?, 'ADMIN', 'admin_promoted_migration', 'user', ?, ?)
                    """,
                    (
                        admin_id,
                        admin_id,
                        f"Promoted existing unambiguous account (id={admin_id}) to sole ADMIN via V2.0 migration.",
                    ),
                )
                _record_migration(
                    conn,
                    "v2_003_promote_akshay_admin",
                    f"Promoted existing account id={admin_id} to sole ADMIN without altering credentials",
                )

    # --- V2.2 Hard Mode migration: per-student custom deadlines on assignment_recipients ---
    all_tables = {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    if "assignment_recipients" in all_tables:
        ar_cols = _table_columns(conn, "assignment_recipients")
        if "custom_deadline_date" not in ar_cols:
            conn.execute("ALTER TABLE assignment_recipients ADD COLUMN custom_deadline_date DATE")
        if "custom_deadline_time" not in ar_cols:
            conn.execute("ALTER TABLE assignment_recipients ADD COLUMN custom_deadline_time TEXT")
        _record_migration(
            conn,
            "v2_2_001_hard_mode",
            "Add per-student custom deadlines and V2.2 rubrics, Q&A, extensions, and savings goals",
        )


def init_db(app: Flask) -> None:
    """Ensure storage folders exist, initialize tables, and apply safe migrations."""
    for folder_key in ("UPLOAD_FOLDER", "SUBMISSIONS_FOLDER", "MATERIALS_FOLDER", "BACKUP_FOLDER"):
        folder = app.config.get(folder_key)
        if folder:
            Path(folder).mkdir(parents=True, exist_ok=True)

    conn = get_connection(app.config["DATABASE_PATH"])
    try:
        # Run existing table upgrades FIRST so new indexes on legacy tables (e.g. users.role) succeed!
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "users" in tables:
            migrate_db(conn, run_promotion=False)
            conn.commit()

        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(schema_sql)

        # Ensure V2.0 migration markers & admin promotion also run cleanly on fresh or upgraded DBs
        migrate_db(conn, run_promotion=True)
        conn.commit()
    finally:
        conn.close()


def init_app(app: Flask) -> None:
    """Register teardown handler and initialize the schema on startup."""
    app.teardown_appcontext(close_db)
    init_db(app)


# ---------------------------------------------------------------------------
# Enterprise Database Operations: Integrity Check & WAL-Safe Hot Backups
# ---------------------------------------------------------------------------

def verify_db_integrity(database_path: str) -> dict[str, Any]:
    """Run read-only integrity and operational health diagnostics on the SQLite DB."""
    db_file = Path(database_path)
    exists = db_file.is_file()
    size_bytes = db_file.stat().st_size if exists else 0
    conn = get_connection(database_path)
    try:
        integrity_rows = conn.execute("PRAGMA integrity_check").fetchall()
        integrity_messages = [str(r[0]) for r in integrity_rows]
        ok = integrity_messages == ["ok"]
        journal_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).upper()
        fk_enabled = bool(conn.execute("PRAGMA foreign_keys").fetchone()[0])
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        table_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
        )
        migrations = [
            dict(r)
            for r in conn.execute(
                "SELECT version, description, applied_at FROM schema_migrations ORDER BY version ASC"
            ).fetchall()
        ]
        return {
            "ok": ok,
            "integrity": "ok" if ok else "; ".join(integrity_messages[:5]),
            "journal_mode": journal_mode,
            "foreign_keys": fk_enabled,
            "page_count": page_count,
            "page_size": page_size,
            "size_bytes": size_bytes,
            "table_count": table_count,
            "migrations": migrations,
        }
    finally:
        conn.close()


def create_hot_backup(
    database_path: str,
    backup_dir: str,
    max_retained: int = 20,
    label: str = "manual",
) -> dict[str, Any]:
    """Create a consistent, zero-downtime SQLite backup using sqlite3.backup().

    Verifies backup integrity and computes SHA-256 checksum before returning.
    Automatically prunes oldest backups beyond `max_retained`.
    """
    bdir = Path(backup_dir).resolve()
    bdir.mkdir(parents=True, exist_ok=True)
    safe_label = "".join(ch for ch in (label or "manual") if ch.isalnum() or ch in ("-", "_"))[:24] or "manual"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup_name = f"assignments_{safe_label}_{stamp}.db"
    target = (bdir / backup_name).resolve()
    if not target.is_relative_to(bdir):
        raise ValueError("Invalid backup target path.")

    src = get_connection(database_path)
    dst = sqlite3.connect(str(target), timeout=15.0)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()

    # Verify the newly created backup file before trusting it
    check = sqlite3.connect(str(target), timeout=10.0)
    try:
        msg = str(check.execute("PRAGMA integrity_check").fetchone()[0])
        if msg != "ok":
            target.unlink(missing_ok=True)
            raise RuntimeError(f"Backup integrity check failed: {msg}")
    finally:
        check.close()

    raw = target.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()

    # Prune oldest backups beyond retention limit (sort by mtime then filename for determinism)
    if max_retained > 0:
        existing = sorted(
            bdir.glob("assignments_*.db"),
            key=lambda p: (p.stat().st_mtime_ns, p.name),
            reverse=True,
        )
        for old in existing[max_retained:]:
            try:
                old.unlink()
            except OSError:
                pass

    return {
        "filename": backup_name,
        "path": str(target),
        "size_bytes": len(raw),
        "sha256": sha256,
        "integrity": "ok",
    }


def list_backups(backup_dir: str) -> list[dict[str, Any]]:
    """List verified backup snapshots newest-first (without exposing absolute host paths)."""
    bdir = Path(backup_dir)
    if not bdir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for p in sorted(bdir.glob("assignments_*.db"), key=lambda f: (f.stat().st_mtime_ns, f.name), reverse=True):
        if not p.is_file():
            continue
        st = p.stat()
        items.append(
            {
                "filename": p.name,
                "size_bytes": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            }
        )
    return items
