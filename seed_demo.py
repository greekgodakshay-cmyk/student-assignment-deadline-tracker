from datetime import date, timedelta
from werkzeug.security import generate_password_hash

from config import Config
from database import SCHEMA_PATH, get_connection

DEMO_USER = {
    "name": "Demo Student",
    "email": "demo@example.com",
    "password": "Demo@12345",
}

DEMO_SUBJECTS = [
    ("Software Engineering", "CS301"),
    ("Computer Networks", "CS302"),
    ("DBMS", "CS303"),
    ("Operating Systems", "CS304"),
]


def _build_demo_assignments(today: date) -> list[dict[str, str]]:
    return [
        {
            "subject": "Software Engineering",
            "title": "SRS Document Draft",
            "description": "Write functional and non-functional requirements with UML references.",
            "due_date": (today - timedelta(days=3)).isoformat(),
            "priority": "High",
            "status": "In Progress",
        },
        {
            "subject": "DBMS",
            "title": "ER Diagram & Normalization Lab",
            "description": "Normalize university schema up to 3NF and verify keys.",
            "due_date": (today - timedelta(days=1)).isoformat(),
            "priority": "High",
            "status": "Pending",
        },
        {
            "subject": "Computer Networks",
            "title": "Subnetting Practice Worksheet",
            "description": "Solve CIDR and VLSM addressing problems for Lab 4.",
            "due_date": today.isoformat(),
            "priority": "Medium",
            "status": "In Progress",
        },
        {
            "subject": "Operating Systems",
            "title": "CPU Scheduling Simulation",
            "description": "Compare FCFS, SJF, and Round Robin turnaround times.",
            "due_date": (today + timedelta(days=2)).isoformat(),
            "priority": "High",
            "status": "Pending",
        },
        {
            "subject": "DBMS",
            "title": "SQL Joins & Indexing Quiz Prep",
            "description": "Review B-tree indexing and multi-table join queries.",
            "due_date": (today + timedelta(days=4)).isoformat(),
            "priority": "Medium",
            "status": "Pending",
        },
        {
            "subject": "Software Engineering",
            "title": "Use Case & Sequence Diagrams",
            "description": "Draw diagrams in StarUML for the semester project.",
            "due_date": (today + timedelta(days=5)).isoformat(),
            "priority": "Medium",
            "status": "In Progress",
        },
        {
            "subject": "Computer Networks",
            "title": "TCP Congestion Control Notes",
            "description": "Summarize AIMD, slow start, and fast retransmit.",
            "due_date": (today + timedelta(days=6)).isoformat(),
            "priority": "Low",
            "status": "Pending",
        },
        {
            "subject": "Operating Systems",
            "title": "Deadlock Detection Case Study",
            "description": "Analyze banker's algorithm with a 4-process example.",
            "due_date": (today + timedelta(days=10)).isoformat(),
            "priority": "Low",
            "status": "Pending",
        },
        {
            "subject": "Software Engineering",
            "title": "Project Proposal Abstract",
            "description": "Submitted initial 1-page project scope for instructor approval.",
            "due_date": (today - timedelta(days=7)).isoformat(),
            "priority": "Medium",
            "status": "Completed",
        },
        {
            "subject": "Computer Networks",
            "title": "OSI Layer Comparison Table",
            "description": "Completed summary table of protocols at each layer.",
            "due_date": (today + timedelta(days=1)).isoformat(),
            "priority": "Low",
            "status": "Completed",
        },
    ]


def seed_demo_data() -> None:
    """Create idempotent demo user, subjects, and assignments in the local database."""
    conn = get_connection(Config.DATABASE_PATH)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))

        email = DEMO_USER["email"].lower()
        user = conn.execute(
            "SELECT id, name, email FROM users WHERE email = ?",
            (email,),
        ).fetchone()

        if user is None:
            cursor = conn.execute(
                "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?)",
                (
                    DEMO_USER["name"],
                    email,
                    generate_password_hash(DEMO_USER["password"]),
                ),
            )
            user_id = cursor.lastrowid
            user_status = "created"
        else:
            user_id = user["id"]
            user_status = "already existed"

        subject_ids: dict[str, int] = {}
        subjects_created = 0
        subjects_existing = 0

        for subject_name, subject_code in DEMO_SUBJECTS:
            row = conn.execute(
                "SELECT id FROM subjects WHERE user_id = ? AND subject_name = ?",
                (user_id, subject_name),
            ).fetchone()
            if row is None:
                cursor = conn.execute(
                    "INSERT INTO subjects (user_id, subject_name, subject_code) VALUES (?, ?, ?)",
                    (user_id, subject_name, subject_code),
                )
                subject_ids[subject_name] = cursor.lastrowid
                subjects_created += 1
            else:
                subject_ids[subject_name] = row["id"]
                subjects_existing += 1

        assignments_created = 0
        assignments_existing = 0
        today = date.today()

        for item in _build_demo_assignments(today):
            subject_id = subject_ids[item["subject"]]
            existing = conn.execute(
                "SELECT id FROM assignments WHERE user_id = ? AND subject_id = ? AND title = ?",
                (user_id, subject_id, item["title"]),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO assignments
                        (user_id, subject_id, title, description, due_date, priority, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        subject_id,
                        item["title"],
                        item["description"],
                        item["due_date"],
                        item["priority"],
                        item["status"],
                    ),
                )
                assignments_created += 1
            else:
                assignments_existing += 1

        conn.commit()
    finally:
        conn.close()

    print(f"Database: {Config.DATABASE_PATH}")
    print(f"Demo user ({DEMO_USER['email']}): {user_status}")
    print(f"Subjects: {subjects_created} created, {subjects_existing} already existed")
    print(
        f"Assignments: {assignments_created} created, "
        f"{assignments_existing} already existed"
    )


if __name__ == "__main__":
    seed_demo_data()
