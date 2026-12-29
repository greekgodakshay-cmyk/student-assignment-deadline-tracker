from tests.conftest import extract_csrf, login_user, register_user


def test_register_success(client):
    resp = client.get("/register")
    token = extract_csrf(resp.get_data(as_text=True))

    res = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Asha Nair",
            "email": "Asha@Example.com",
            "password": "StrongPass1!",
            "confirm_password": "StrongPass1!",
        },
        follow_redirects=True,
    )
    html = res.get_data(as_text=True)
    assert res.status_code == 200
    assert "Registration successful! Please sign in." in html


def test_register_duplicate_email_rejected_case_insensitive(client):
    register_user(client, "User One", "student@example.com", "StrongPass1!")

    token = extract_csrf(client.get("/register").get_data(as_text=True))
    res = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "User Two",
            "email": "STUDENT@example.com",
            "password": "StrongPass1!",
            "confirm_password": "StrongPass1!",
        },
    )
    html = res.get_data(as_text=True)
    assert res.status_code == 200
    assert "An account with this email already exists." in html


def test_register_weak_password_and_mismatch_rejected(client):
    token = extract_csrf(client.get("/register").get_data(as_text=True))
    res_weak = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Weak Pass",
            "email": "weak@example.com",
            "password": "short",
            "confirm_password": "short",
        },
    )
    assert "Password must be at least 8 characters long." in res_weak.get_data(as_text=True)

    res_mismatch = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "Mismatch Pass",
            "email": "mismatch@example.com",
            "password": "LongPassword1",
            "confirm_password": "LongPassword2",
        },
    )
    assert "Passwords do not match." in res_mismatch.get_data(as_text=True)


def test_login_wrong_password_rejected_with_generic_message(client):
    register_user(client, "Alice", "alice@example.com", "Password@123")
    token = extract_csrf(client.get("/login").get_data(as_text=True))

    res_wrong_pw = client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": "alice@example.com",
            "password": "WrongPassword!",
        },
    )
    res_unknown_email = client.post(
        "/login",
        data={
            "csrf_token": token,
            "email": "nobody@example.com",
            "password": "WrongPassword!",
        },
    )
    assert "Invalid email or password." in res_wrong_pw.get_data(as_text=True)
    assert "Invalid email or password." in res_unknown_email.get_data(as_text=True)


def test_protected_routes_redirect_when_logged_out(client):
    for path in ["/dashboard", "/subjects", "/assignments", "/assignments/add", "/deadlines"]:
        res = client.get(path, follow_redirects=False)
        assert res.status_code == 302
        assert "/login" in res.headers["Location"]


def test_login_ignores_external_next_parameter(client):
    register_user(client, "Alice", "alice@example.com", "Password@123")
    token = extract_csrf(client.get("/login").get_data(as_text=True))

    res = client.post(
        "/login?next=https://evil.example.com",
        data={
            "csrf_token": token,
            "email": "alice@example.com",
            "password": "Password@123",
        },
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert res.headers["Location"].endswith("/dashboard")


def test_logout_clears_session(client):
    register_user(client, "Alice", "alice@example.com", "Password@123")
    token = login_user(client, "alice@example.com", "Password@123")

    res = client.post("/logout", data={"csrf_token": token}, follow_redirects=False)
    assert res.status_code == 302
    assert "/login" in res.headers["Location"]

    dash = client.get("/dashboard", follow_redirects=False)
    assert dash.status_code == 302
    assert "/login" in dash.headers["Location"]


def test_csrf_missing_and_invalid_rejected(auth_client):
    client, token = auth_client

    res_missing = client.post(
        "/subjects/add",
        data={"subject_name": "Physics", "subject_code": "PH101"},
    )
    assert res_missing.status_code == 400

    res_invalid = client.post(
        "/subjects/add",
        data={
            "csrf_token": "not-a-valid-token",
            "subject_name": "Physics",
            "subject_code": "PH101",
        },
    )
    assert res_invalid.status_code == 400

    res_valid = client.post(
        "/subjects/add",
        data={
            "csrf_token": token,
            "subject_name": "Physics",
            "subject_code": "PH101",
        },
        follow_redirects=True,
    )
    assert res_valid.status_code == 200
    assert "Physics" in res_valid.get_data(as_text=True)
