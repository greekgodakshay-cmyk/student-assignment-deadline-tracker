from datetime import date, timedelta


def _add_subject(client, token: str, name: str, code: str = ""):
    return client.post(
        "/subjects/add",
        data={"csrf_token": token, "subject_name": name, "subject_code": code},
        follow_redirects=True,
    )


def test_add_edit_delete_subject(auth_client):
    client, token = auth_client

    res_add = _add_subject(client, token, "Operating Systems", "CS304")
    html = res_add.get_data(as_text=True)
    assert res_add.status_code == 200
    assert "Subject added successfully." in html
    assert "Operating Systems" in html

    res_edit = client.post(
        "/subjects/edit/1",
        data={
            "csrf_token": token,
            "subject_name": "Advanced Operating Systems",
            "subject_code": "CS404",
        },
        follow_redirects=True,
    )
    edit_html = res_edit.get_data(as_text=True)
    assert "Subject updated successfully." in edit_html
    assert "Advanced Operating Systems" in edit_html

    res_delete = client.post(
        "/subjects/delete/1",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    delete_html = res_delete.get_data(as_text=True)
    assert "Subject deleted." in delete_html
    assert "Advanced Operating Systems" not in delete_html


def test_duplicate_subject_rejected_case_insensitive(auth_client):
    client, token = auth_client
    _add_subject(client, token, "Computer Networks", "CS302")

    res_dup = _add_subject(client, token, "computer networks", "CS302")
    assert "You already have a subject with this name." in res_dup.get_data(as_text=True)


def test_subject_validation_rejects_empty_and_overlong_name(auth_client):
    client, token = auth_client

    res_empty = _add_subject(client, token, "   ", "CS101")
    assert "Subject name is required." in res_empty.get_data(as_text=True)

    res_long = _add_subject(client, token, "A" * 101, "CS101")
    assert "Subject name must be at most 100 characters." in res_long.get_data(as_text=True)


def test_delete_subject_with_assignments_is_blocked(auth_client):
    client, token = auth_client
    _add_subject(client, token, "DBMS", "CS303")

    client.post(
        "/assignments/add",
        data={
            "csrf_token": token,
            "title": "Normalization Lab",
            "description": "3NF exercise",
            "subject_id": "1",
            "due_date": (date.today() + timedelta(days=3)).isoformat(),
            "priority": "High",
            "status": "Pending",
        },
        follow_redirects=True,
    )

    res_del = client.post(
        "/subjects/delete/1",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    html = res_del.get_data(as_text=True)
    assert "Delete or reassign its assignments first." in html
    assert "DBMS" in html


def test_subject_ownership_isolation(auth_client, second_auth_client):
    client_a, token_a = auth_client
    client_b, token_b = second_auth_client

    _add_subject(client_a, token_a, "Compiler Design", "CS401")

    assert client_b.get("/subjects?edit=1").status_code == 404
    assert (
        client_b.post(
            "/subjects/edit/1",
            data={"csrf_token": token_b, "subject_name": "Hacked", "subject_code": "X"},
        ).status_code
        == 404
    )
    assert (
        client_b.post("/subjects/delete/1", data={"csrf_token": token_b}).status_code == 404
    )

    list_b = client_b.get("/subjects").get_data(as_text=True)
    assert "Compiler Design" not in list_b
