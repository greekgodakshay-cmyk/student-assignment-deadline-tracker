from datetime import date, timedelta

from app import create_app
from tests.conftest import extract_csrf


def _create_subject(client, token: str, name: str, code: str = "CS100"):
    client.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": name, "subject_code": code},
        follow_redirects=True,
    )


def _create_assignment(
    client,
    token: str,
    title: str,
    subject_id: str = "1",
    due_date: str = "",
    priority: str = "Medium",
    status: str = "Pending",
    description: str = "",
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
        },
        follow_redirects=True,
    )


def test_assignment_crud_and_quick_status(auth_client):
    client, token = auth_client
    _create_subject(client, token, "Software Engineering", "CS301")

    due = (date.today() + timedelta(days=4)).isoformat()
    res_add = _create_assignment(
        client,
        token,
        "SRS Document",
        subject_id="1",
        due_date=due,
        priority="High",
        status="Pending",
        description="Draft sections 1-3",
    )
    assert "Assignment added successfully." in res_add.get_data(as_text=True)
    assert "SRS Document" in res_add.get_data(as_text=True)

    res_edit = client.post(
        "/assignments/edit/1",
        data={
            "csrf_token": token,
            "title": "SRS Final Document",
            "description": "Updated with UML",
            "subject_id": "1",
            "due_date": due,
            "priority": "Low",
            "status": "In Progress",
        },
        follow_redirects=True,
    )
    edit_html = res_edit.get_data(as_text=True)
    assert "Assignment updated successfully." in edit_html
    assert "SRS Final Document" in edit_html

    res_status = client.post(
        "/assignments/status/1",
        data={"csrf_token": token, "status": "Completed"},
        follow_redirects=True,
    )
    assert "Assignment marked as Completed." in res_status.get_data(as_text=True)

    res_delete = client.post(
        "/assignments/delete/1",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    del_html = res_delete.get_data(as_text=True)
    assert "Assignment deleted." in del_html
    assert "SRS Final Document" not in del_html


def test_assignment_validation_rejects_invalid_inputs(auth_client):
    client, token = auth_client
    _create_subject(client, token, "DBMS", "CS303")

    res_missing_title = _create_assignment(client, token, "")
    assert "Assignment title is required." in res_missing_title.get_data(as_text=True)

    res_bad_date = _create_assignment(client, token, "Quiz", due_date="2026-02-30")
    assert "Due date must be a valid date (YYYY-MM-DD)." in res_bad_date.get_data(as_text=True)

    res_bad_priority = _create_assignment(client, token, "Quiz", priority="Urgent")
    assert "Priority must be Low, Medium, or High." in res_bad_priority.get_data(as_text=True)

    res_bad_status = _create_assignment(client, token, "Quiz", status="Archived")
    assert "Status must be Pending, In Progress, or Completed." in res_bad_status.get_data(
        as_text=True
    )


def test_assignment_ownership_isolation(auth_client, second_auth_client):
    client_a, token_a = auth_client
    client_b, token_b = second_auth_client

    _create_subject(client_a, token_a, "Algorithms", "CS201")
    _create_assignment(client_a, token_a, "Secret Homework", subject_id="1")

    assert client_b.get("/assignments/edit/1").status_code == 404
    assert (
        client_b.post(
            "/assignments/edit/1",
            data={
                "csrf_token": token_b,
                "title": "Tampered",
                "subject_id": "1",
                "due_date": date.today().isoformat(),
                "priority": "High",
                "status": "Pending",
            },
        ).status_code
        == 404
    )
    assert (
        client_b.post("/assignments/delete/1", data={"csrf_token": token_b}).status_code == 404
    )
    assert (
        client_b.post(
            "/assignments/status/1",
            data={"csrf_token": token_b, "status": "Completed"},
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            "/assignments/add",
            data={
                "csrf_token": token_b,
                "title": "Attach to Alice Subject",
                "subject_id": "1",
                "due_date": date.today().isoformat(),
                "priority": "High",
                "status": "Pending",
            },
        ).status_code
        == 404
    )

    assert "Secret Homework" not in client_b.get("/assignments").get_data(as_text=True)
    assert "Secret Homework" not in client_b.get("/deadlines").get_data(as_text=True)


def test_overdue_logic_dashboard_and_deadlines(auth_client):
    client, token = auth_client
    _create_subject(client, token, "Networks", "CS302")

    today = date.today()
    _create_assignment(
        client,
        token,
        "Overdue Pending Task",
        due_date=(today - timedelta(days=2)).isoformat(),
        priority="High",
        status="Pending",
    )
    _create_assignment(
        client,
        token,
        "Past Completed Task",
        due_date=(today - timedelta(days=5)).isoformat(),
        priority="Low",
        status="Completed",
    )
    _create_assignment(
        client,
        token,
        "Upcoming In Progress",
        due_date=(today + timedelta(days=3)).isoformat(),
        priority="Medium",
        status="In Progress",
    )

    dash_html = client.get("/dashboard").get_data(as_text=True)
    assert "Overdue Pending Task" in dash_html
    assert "Upcoming In Progress" in dash_html
    assert "Past Completed Task" not in dash_html

    deadlines_html = client.get("/deadlines").get_data(as_text=True)
    assert "Overdue (1)" in deadlines_html
    assert "Upcoming (1)" in deadlines_html
    assert "2 days overdue" in deadlines_html
    assert "3 days left" in deadlines_html
    assert "Past Completed Task" not in deadlines_html


def test_search_like_escaping_and_combined_filters(auth_client):
    client, token = auth_client
    _create_subject(client, token, "DBMS", "CS303")
    _create_subject(client, token, "OS", "CS304")

    today = date.today()
    _create_assignment(
        client,
        token,
        "100% SQL Lab",
        subject_id="1",
        due_date=(today - timedelta(days=1)).isoformat(),
        priority="High",
        status="Pending",
        description="Use query_plan",
    )
    _create_assignment(
        client,
        token,
        "Memory Paging",
        subject_id="2",
        due_date=(today + timedelta(days=2)).isoformat(),
        priority="Low",
        status="In Progress",
        description="Virtual memory notes",
    )

    # Search for literal % should match only "100% SQL Lab", not "Memory Paging"
    res_pct = client.get("/assignments?q=100%25").get_data(as_text=True)
    assert "100% SQL Lab" in res_pct
    assert "Memory Paging" not in res_pct

    # Search for literal _
    res_under = client.get("/assignments?q=query_plan").get_data(as_text=True)
    assert "100% SQL Lab" in res_under
    assert "Memory Paging" not in res_under

    # Filter by subject + status + priority + overdue
    res_combo = client.get(
        "/assignments?subject_id=1&status=Pending&priority=High&overdue=1"
    ).get_data(as_text=True)
    assert "100% SQL Lab" in res_combo
    assert "Memory Paging" not in res_combo

    # Filter mismatch returns empty list
    res_none = client.get("/assignments?subject_id=2&overdue=1").get_data(as_text=True)
    assert "Memory Paging" not in res_none
    assert "Assignment List (0)" in res_none


def test_persistence_across_reopening_database(db_path: str):
    app1 = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "SECRET_KEY": "persist-secret-key",
            "SESSION_COOKIE_SECURE": False,
        }
    )
    c1 = app1.test_client()
    t1 = extract_csrf(c1.get("/register").get_data(as_text=True))
    c1.post(
        "/register",
        data={
            "csrf_token": t1,
            "name": "Persistent Student",
            "email": "persist@example.com",
            "password": "Password@123",
            "confirm_password": "Password@123",
        },
    )
    t1 = extract_csrf(c1.get("/login").get_data(as_text=True))
    c1.post(
        "/login",
        data={"csrf_token": t1, "email": "persist@example.com", "password": "Password@123"},
    )
    t1 = extract_csrf(c1.get("/subjects").get_data(as_text=True))
    c1.post(
        "/subjects/add",
        data={"csrf_token": t1, "subject_name": "Data Structures", "subject_code": "CS201"},
    )
    _create_assignment(
        c1,
        t1,
        "Binary Search Tree Lab",
        subject_id="1",
        due_date=(date.today() + timedelta(days=5)).isoformat(),
        priority="High",
        status="In Progress",
    )

    # Reopen a fresh Flask app instance pointing to the same SQLite database file
    app2 = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "SECRET_KEY": "persist-secret-key",
            "SESSION_COOKIE_SECURE": False,
        }
    )
    c2 = app2.test_client()
    t2 = extract_csrf(c2.get("/login").get_data(as_text=True))
    c2.post(
        "/login",
        data={"csrf_token": t2, "email": "persist@example.com", "password": "Password@123"},
    )
    html = c2.get("/assignments").get_data(as_text=True)
    assert "Binary Search Tree Lab" in html
    assert "Data Structures" in html
