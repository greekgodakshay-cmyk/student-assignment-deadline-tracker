"""Comprehensive tests for upgraded features A through M, migrations, and security."""

import io
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from app import create_app
from services import advance_date, build_workload, score_assignment


def _add_subject(client, token: str, name: str, code: str = "CS301"):
    return client.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": name, "subject_code": code},
        follow_redirects=True,
    )


def _add_assignment(
    client,
    token: str,
    title: str,
    subject_id: str = "1",
    due_date: str = "",
    priority: str = "Medium",
    status: str = "Pending",
    estimated_minutes: str = "60",
    description: str = "",
    recurrence_frequency: str = "",
):
    if not due_date:
        due_date = (date.today() + timedelta(days=2)).isoformat()
    return client.post(
        "/assignments/add",
        data={
            "csrf_token": token,
            "title": title,
            "description": description,
            "subject_id": subject_id,
            "due_date": due_date,
            "priority": priority,
            "status": status,
            "estimated_minutes": estimated_minutes,
            "recurrence_frequency": recurrence_frequency,
        },
        follow_redirects=True,
    )


def test_legacy_database_migration_preserves_existing_records(tmp_path: Path):
    """Simulates upgrading a pre-existing v1 SQLite database without losing rows."""
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            subject_name TEXT NOT NULL,
            subject_code TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            subject_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            due_date DATE NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium',
            status TEXT NOT NULL DEFAULT 'Pending',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO users (name, email, password_hash)
            VALUES ('Legacy Student', 'legacy@example.com', 'scrypt:fakehash');
        INSERT INTO subjects (user_id, subject_name, subject_code)
            VALUES (1, 'Legacy DBMS', 'CS303');
        INSERT INTO assignments (user_id, subject_id, title, description, due_date, priority, status)
            VALUES (1, 1, 'Existing Completed Lab', 'Old row', '2026-11-01', 'High', 'Completed');
        INSERT INTO assignments (user_id, subject_id, title, description, due_date, priority, status)
            VALUES (1, 1, 'Existing Pending Lab', 'Old pending', '2026-12-30', 'Medium', 'Pending');
        """
    )
    conn.commit()
    conn.close()

    # Boot app twice to confirm idempotent migration
    for _ in range(2):
        create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": str(db_file),
                "UPLOAD_FOLDER": str(tmp_path / "uploads"),
                "SECRET_KEY": "migration-test",
            }
        )

    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 2
        done_row = conn.execute("SELECT completed_at, estimated_minutes FROM assignments WHERE id = 1").fetchone()
        assert done_row["completed_at"] is not None
        assert done_row["estimated_minutes"] == 60
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for required in ("subtasks", "attachments", "notifications", "focus_sessions", "recurring_rules", "activity_logs"):
            assert required in tables
    finally:
        conn.close()


def test_advanced_search_by_subject_deadline_and_urgency_sort(auth_client):
    client, token = auth_client
    _add_subject(client, token, "Compiler Design", "CS501")
    _add_subject(client, token, "Database Systems", "CS502")
    today = date.today()

    _add_assignment(
        client, token, "Lexical Analyzer", "1",
        due_date=(today + timedelta(days=1)).isoformat(), priority="High", estimated_minutes="180"
    )
    _add_assignment(
        client, token, "B-Tree Notes", "2",
        due_date=(today + timedelta(days=12)).isoformat(), priority="Low", estimated_minutes="30"
    )

    # Search by subject name & code
    html_name = client.get("/assignments?q=Compiler").get_data(as_text=True)
    assert "Lexical Analyzer" in html_name
    assert "B-Tree Notes" not in html_name

    html_code = client.get("/assignments?q=CS502").get_data(as_text=True)
    assert "B-Tree Notes" in html_code
    assert "Lexical Analyzer" not in html_code

    # Filter by deadline window
    html_week = client.get("/assignments?deadline=week").get_data(as_text=True)
    assert "Lexical Analyzer" in html_week
    assert "B-Tree Notes" not in html_week

    # Filter by date range
    html_range = client.get(
        f"/assignments?due_from={(today + timedelta(days=5)).isoformat()}"
    ).get_data(as_text=True)
    assert "B-Tree Notes" in html_range
    assert "Lexical Analyzer" not in html_range

    # Sort by urgency places Lexical Analyzer before B-Tree Notes
    html_urg = client.get("/assignments?sort=urgency").get_data(as_text=True)
    assert html_urg.index("Lexical Analyzer") < html_urg.index("B-Tree Notes")


def test_recommendation_scoring_is_deterministic_and_logical():
    today = date(2026, 12, 25)
    overdue_high = {
        "status": "In Progress", "due_date": "2026-12-23",
        "priority": "High", "estimated_minutes": 180,
    }
    later_low = {
        "status": "Pending", "due_date": "2027-01-15",
        "priority": "Low", "estimated_minutes": 30,
    }
    completed = {
        "status": "Completed", "due_date": "2026-12-20",
        "priority": "High", "estimated_minutes": 240,
    }
    s_high, reason_high = score_assignment(overdue_high, today=today)
    s_low, _ = score_assignment(later_low, today=today)
    s_done, _ = score_assignment(completed, today=today)
    assert s_high > s_low > s_done == 0
    assert "Overdue by 2d" in reason_high
    assert "High priority" in reason_high
    assert "Already in progress" in reason_high


def test_notifications_generate_deduplicate_and_mark_read(auth_client, app):
    client, token = auth_client
    _add_subject(client, token, "Operating Systems", "CS304")
    today = date.today()
    _add_assignment(client, token, "Overdue Task", "1", due_date=(today - timedelta(days=2)).isoformat(), priority="High")
    _add_assignment(client, token, "Due Today Task", "1", due_date=today.isoformat(), priority="Medium")
    _add_assignment(client, token, "Soon Task", "1", due_date=(today + timedelta(days=2)).isoformat(), priority="Low")
    _add_assignment(client, token, "Far Task", "1", due_date=(today + timedelta(days=20)).isoformat(), priority="Low")

    # Visit multiple pages to trigger sync repeatedly
    client.get("/dashboard")
    client.get("/notifications")
    res = client.get("/notifications")
    html = res.get_data(as_text=True)
    assert "Overdue Task" in html
    assert "Due Today Task" in html
    assert "Soon Task" in html
    assert "Far Task" not in html

    with app.app_context():
        import database
        cnt = database.get_db().execute("SELECT COUNT(*) FROM notifications WHERE user_id = 1").fetchone()[0]
        assert cnt == 3

    # Mark all read
    res_read = client.post("/notifications/read-all", data={"csrf_token": token}, follow_redirects=True)
    assert "All notifications marked as read." in res_read.get_data(as_text=True)
    assert "Unread (0)" in res_read.get_data(as_text=True)


def test_calendar_month_accuracy_and_navigation(auth_client):
    client, token = auth_client
    _add_subject(client, token, "Networks", "CS302")
    today = date.today()
    _add_assignment(client, token, "Calendar Visible Lab", "1", due_date=today.isoformat(), status="In Progress")

    html_curr = client.get(f"/calendar?year={today.year}&month={today.month}").get_data(as_text=True)
    assert "Calendar Visible Lab" in html_curr
    assert f"{today.year}" in html_curr

    # Next month should still render 200 OK cleanly
    next_month = 1 if today.month == 12 else today.month + 1
    next_year = today.year + 1 if today.month == 12 else today.year
    res_next = client.get(f"/calendar?year={next_year}&month={next_month}")
    assert res_next.status_code == 200


def test_subtasks_crud_and_progress_persistence(auth_client, second_auth_client):
    client, token = auth_client
    other, other_token = second_auth_client
    _add_subject(client, token, "SE", "CS301")
    _add_assignment(client, token, "Mini Project", "1")

    client.post("/assignments/1/subtasks/add", data={"csrf_token": token, "title": "Design schema"})
    client.post("/assignments/1/subtasks/add", data={"csrf_token": token, "title": "Write tests"})
    detail = client.get("/assignments/1").get_data(as_text=True)
    assert "0 / 2 (0%)" in detail

    # Toggle first subtask completed
    client.post("/subtasks/1/toggle", data={"csrf_token": token})
    detail2 = client.get("/assignments/1").get_data(as_text=True)
    assert "1 / 2 (50%)" in detail2

    # Edit subtask
    client.post("/subtasks/2/edit", data={"csrf_token": token, "title": "Write pytest suite"})
    assert "Write pytest suite" in client.get("/assignments/1").get_data(as_text=True)

    # Progress also appears on assignment list
    assert "1/2 subtasks (50%)" in client.get("/assignments").get_data(as_text=True)

    # Cross-user isolation
    assert other.post("/subtasks/1/toggle", data={"csrf_token": other_token}).status_code == 404
    assert other.post("/subtasks/1/delete", data={"csrf_token": other_token}).status_code == 404
    assert other.post("/assignments/1/subtasks/add", data={"csrf_token": other_token, "title": "Steal"}).status_code == 404

    # Delete subtask
    client.post("/subtasks/2/delete", data={"csrf_token": token})
    assert "1 / 1 (100%)" in client.get("/assignments/1").get_data(as_text=True)


def test_attachment_upload_download_validation_and_isolation(auth_client, second_auth_client, app):
    client, token = auth_client
    other, other_token = second_auth_client
    _add_subject(client, token, "DBMS", "CS303")
    _add_assignment(client, token, "Reference Task", "1")

    # Reject disallowed executable extension
    res_bad = client.post(
        "/assignments/1/attachments/upload",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"MZevil"), "malware.exe"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "Unsupported file type." in res_bad.get_data(as_text=True)

    # Accept valid PDF with path traversal filename — filename must be sanitized
    res_ok = client.post(
        "/assignments/1/attachments/upload",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"%PDF-1.4\nsample content"), "../../evil_notes.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "evil_notes.pdf" in res_ok.get_data(as_text=True)

    # Verify stored filename on disk is UUID-based inside UPLOAD_FOLDER
    with app.app_context():
        import database
        row = database.get_db().execute("SELECT stored_filename FROM attachments WHERE id = 1").fetchone()
        assert row is not None
        assert ".." not in row["stored_filename"]
        stored_path = Path(app.config["UPLOAD_FOLDER"]) / row["stored_filename"]
        assert stored_path.is_file()

    # Owner download works (close response to release file lock on Windows)
    dl = client.get("/attachments/1/download")
    assert dl.status_code == 200
    assert dl.data.startswith(b"%PDF-1.4")
    dl.close()

    # Other user cannot download or delete
    assert other.get("/attachments/1/download").status_code == 404
    assert other.post("/attachments/1/delete", data={"csrf_token": other_token}).status_code == 404

    # Delete removes DB record and file on disk
    client.post("/attachments/1/delete", data={"csrf_token": token})
    assert not stored_path.exists()


def test_pdf_report_overall_and_subject_wise(auth_client, second_auth_client):
    client, token = auth_client
    other, _ = second_auth_client
    _add_subject(client, token, "Software Engineering", "CS301")
    _add_subject(client, token, "Computer Networks", "CS302")
    _add_assignment(client, token, "SRS Draft (Final) — Part 1", "1", priority="High", status="Completed")
    _add_assignment(client, token, "TCP Congestion Study", "2", priority="Medium", status="Pending")

    res_all = client.get("/reports/pdf")
    assert res_all.status_code == 200
    assert res_all.mimetype == "application/pdf"
    assert res_all.data.startswith(b"%PDF-1.4")
    assert b"%%EOF" in res_all.data
    assert b"Overall Assignment Progress Report" in res_all.data
    assert b"Computer Networks" in res_all.data

    res_sub = client.get("/reports/pdf?subject_id=1")
    assert res_sub.status_code == 200
    assert b"Software Engineering" in res_sub.data
    assert b"TCP Congestion Study" not in res_sub.data

    # Other user cannot export Alice's subject PDF
    assert other.get("/reports/pdf?subject_id=1").status_code == 404


def test_focus_timer_persistence_and_deduplication(auth_client, second_auth_client):
    client, token = auth_client
    other, other_token = second_auth_client
    _add_subject(client, token, "OS", "CS304")
    _add_assignment(client, token, "Paging Lab", "1")

    # First save succeeds (201)
    r1 = client.post(
        "/focus/sessions",
        json={
            "mode": "focus",
            "duration_minutes": 25,
            "assignment_id": 1,
            "client_session_key": "unique-key-123",
        },
        headers={"X-CSRFToken": token},
    )
    assert r1.status_code == 201
    assert r1.get_json()["saved"] is True
    assert r1.get_json()["total_minutes"] == 25

    # Duplicate key returns 200 duplicate=True without double-counting
    r2 = client.post(
        "/focus/sessions",
        json={
            "mode": "focus",
            "duration_minutes": 25,
            "assignment_id": 1,
            "client_session_key": "unique-key-123",
        },
        headers={"X-CSRFToken": token},
    )
    assert r2.status_code == 200
    assert r2.get_json()["duplicate"] is True
    assert r2.get_json()["total_minutes"] == 25

    # Missing CSRF rejected
    assert client.post("/focus/sessions", json={"mode": "focus", "duration_minutes": 25}).status_code == 400

    # Other user cannot link to Alice's assignment
    r_iso = other.post(
        "/focus/sessions",
        json={"mode": "focus", "duration_minutes": 25, "assignment_id": 1, "client_session_key": "k2"},
        headers={"X-CSRFToken": other_token},
    )
    assert r_iso.status_code == 404


def test_recurring_assignments_deduplication_and_month_end_clamping(auth_client, app):
    # Test month-end clamping helper directly
    assert advance_date(date(2026, 1, 31), "monthly", 1) == date(2026, 2, 28)
    assert advance_date(date(2028, 1, 31), "monthly", 1) == date(2028, 2, 29)
    assert advance_date(date(2026, 12, 25), "weekly", 2) == date(2027, 1, 8)

    client, token = auth_client
    _add_subject(client, token, "Networks", "CS302")
    today = date.today()

    res = client.post(
        "/recurring/add",
        data={
            "csrf_token": token,
            "title": "Weekly Lab Log",
            "subject_id": "1",
            "frequency": "weekly",
            "interval_value": "1",
            "start_date": today.isoformat(),
            "end_date": (today + timedelta(days=45)).isoformat(),
            "priority": "Medium",
            "estimated_minutes": "45",
        },
        follow_redirects=True,
    )
    assert "Recurring rule created" in res.get_data(as_text=True)

    # Re-visiting /assignments repeatedly must NOT duplicate generated rows
    client.get("/assignments")
    client.get("/dashboard")
    with app.app_context():
        import database
        cnt = database.get_db().execute(
            "SELECT COUNT(*) FROM assignments WHERE title = 'Weekly Lab Log'"
        ).fetchone()[0]
        assert cnt == 5  # day 0, 7, 14, 21, 28 within 30-day rolling horizon

    # Pause & resume active rule
    client.post("/recurring/toggle/1", data={"csrf_token": token})
    assert "Paused" in client.get("/recurring").get_data(as_text=True)
    client.post("/recurring/toggle/1", data={"csrf_token": token})
    assert "Active" in client.get("/recurring").get_data(as_text=True)


def test_workload_overload_analytics_and_activity_isolation(auth_client, second_auth_client):
    client, token = auth_client
    other, _ = second_auth_client
    _add_subject(client, token, "Algorithms", "CS201")
    today = date.today()
    _add_assignment(
        client, token, "Heavy Lab A", "1",
        due_date=(today + timedelta(days=1)).isoformat(), priority="High", estimated_minutes="180"
    )
    _add_assignment(
        client, token, "Heavy Lab B", "1",
        due_date=(today + timedelta(days=1)).isoformat(), priority="Medium", estimated_minutes="150"
    )
    _add_assignment(
        client, token, "Finished Task", "1",
        due_date=today.isoformat(), priority="Low", status="Completed", estimated_minutes="60"
    )

    wl_html = client.get("/workload?limit_hours=4").get_data(as_text=True)
    assert "Overloaded Days Detected:" in wl_html
    assert "5h 30m" in wl_html

    an_html = client.get("/analytics").get_data(as_text=True)
    assert "33%" in an_html
    assert "Weekly Productivity" in an_html

    act_a = client.get("/activity").get_data(as_text=True)
    assert "Heavy Lab A" in act_a
    assert "Finished Task" in act_a

    # Activity history is strictly scoped to user (both HTML and JSON endpoints)
    act_b = other.get("/activity").get_data(as_text=True)
    assert "Heavy Lab A" not in act_b
    recent_a = client.get("/activity/recent").get_json()["items"]
    assert any("Heavy Lab A" in item["description"] for item in recent_a)
    recent_b = other.get("/activity/recent").get_json()["items"]
    assert not any("Heavy Lab A" in item["description"] for item in recent_b)

    # Notification preview endpoint returns scoped JSON
    preview_a = client.get("/notifications/preview").get_json()
    assert "unread_count" in preview_a
    assert "items" in preview_a


def test_dashboard_cards_links_counts_empty_states_and_radar_data(auth_client):
    import json
    import re
    from urllib.parse import unquote

    client, token = auth_client

    # Empty state: zero assignments
    dash_empty = client.get("/dashboard").get_data(as_text=True)
    assert 'href="/assignments"' in dash_empty
    assert 'href="/assignments?status=Pending"' in dash_empty
    assert 'href="/assignments?status=In+Progress"' in dash_empty
    assert 'href="/assignments?status=Completed"' in dash_empty
    assert 'href="/assignments?deadline=overdue"' in dash_empty
    assert "No assignments yet" in dash_empty

    radar_match_empty = re.search(
        r'<script type="application/json" data-radar-payload>(.*?)</script>',
        dash_empty,
        re.DOTALL,
    )
    assert radar_match_empty is not None
    radar_empty = json.loads(radar_match_empty.group(1))
    assert radar_empty["summary"]["total"] == 0
    assert radar_empty["nodes"] == []
    assert radar_empty["status_text"] == "No assignments yet"

    # Empty category messages on /assignments
    assert "No pending assignments." in client.get("/assignments?status=Pending").get_data(as_text=True)
    assert "No assignments are in progress." in client.get("/assignments?status=In+Progress").get_data(as_text=True)
    assert "No completed assignments." in client.get("/assignments?status=Completed").get_data(as_text=True)
    assert "No overdue assignments." in client.get("/assignments?deadline=overdue").get_data(as_text=True)

    # Populate assignments covering all statuses + overdue (without In Progress so that stays empty)
    _add_subject(client, token, "Algorithms", "CS201")
    today = date.today()
    _add_assignment(
        client, token, "Overdue Pending Lab", "1",
        due_date=(today - timedelta(days=3)).isoformat(), priority="High", status="Pending"
    )
    _add_assignment(
        client, token, "Future Pending Quiz", "1",
        due_date=(today + timedelta(days=2)).isoformat(), priority="Medium", status="Pending"
    )
    _add_assignment(
        client, token, "Completed Past Lab", "1",
        due_date=(today - timedelta(days=5)).isoformat(), priority="Low", status="Completed"
    )

    dash_html = client.get("/dashboard").get_data(as_text=True)

    # Extract hrefs and numeric values from the 5 personal assignment stat cards
    stats_block = dash_html.split('aria-label="Assignment statistics"', 1)[1].split("</section>", 1)[0]
    cards = re.findall(
        r'<a href="([^"]+)" class="stat-card[^"]*".*?<strong class="stat-value tabular-num">(\d+)</strong>',
        stats_block,
        re.DOTALL,
    )
    assert len(cards) == 5
    for href, count_str in cards:
        expected_count = int(count_str)
        list_html = client.get(href).get_data(as_text=True)
        assert f"Assignment List ({expected_count})" in list_html

    # Confirm specific counts: total=3, pending=2, in_progress=0, completed=1, overdue=1
    card_map = {unquote(href): int(cnt) for href, cnt in cards}
    assert card_map["/assignments"] == 3
    assert card_map["/assignments?status=Pending"] == 2
    assert card_map["/assignments?status=In+Progress"] == 0
    assert card_map["/assignments?status=Completed"] == 1
    assert card_map["/assignments?deadline=overdue"] == 1

    # In Progress card target still shows clear empty message
    assert "No assignments are in progress." in client.get("/assignments?status=In+Progress").get_data(as_text=True)
    # Overdue card target contains only the overdue pending task, not completed past task
    overdue_html = client.get("/assignments?deadline=overdue").get_data(as_text=True)
    assert "Overdue Pending Lab" in overdue_html
    assert "Completed Past Lab" not in overdue_html
    assert "Future Pending Quiz" not in overdue_html

    # Academic Radar contains real active assignments only (excludes completed)
    radar_match = re.search(
        r'<script type="application/json" data-radar-payload>(.*?)</script>',
        dash_html,
        re.DOTALL,
    )
    assert radar_match is not None
    radar_data = json.loads(radar_match.group(1))
    assert radar_data["summary"]["overdue"] == 1
    assert radar_data["summary"]["due_soon"] == 1
    assert radar_data["summary"]["active"] == 2
    node_titles = [n["title"] for n in radar_data["nodes"]]
    assert "Overdue Pending Lab" in node_titles
    assert "Future Pending Quiz" in node_titles
    assert "Completed Past Lab" not in node_titles
    assert radar_data["nodes"][0]["url"].startswith("/assignments/")
    assert "1 overdue" in radar_data["status_text"]

    # When all assignments are completed, radar shows "All caught up"
    client.post("/assignments/status/1", data={"csrf_token": token, "status": "Completed"})
    client.post("/assignments/status/2", data={"csrf_token": token, "status": "Completed"})
    dash_done = client.get("/dashboard").get_data(as_text=True)
    assert "All caught up" in dash_done
    radar_done_match = re.search(
        r'<script type="application/json" data-radar-payload>(.*?)</script>',
        dash_done,
        re.DOTALL,
    )
    radar_done = json.loads(radar_done_match.group(1))
    assert radar_done["summary"]["active"] == 0
    assert radar_done["summary"]["completed"] == 3
    assert radar_done["nodes"] == []

