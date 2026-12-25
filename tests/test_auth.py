import pytest
from pydantic import ValidationError

from app.config import Settings
from app.models import Role
from tests.conftest import PASSWORD


def test_login_returns_a_working_token(client, users):
    response = client.post("/auth/token", data={"username": "operator", "password": PASSWORD})
    assert response.status_code == 200
    token = response.json()["access_token"]
    me = client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["username"] == "operator"
    assert "password_hash" not in me.json()


@pytest.mark.parametrize("username", ["operator", "nobody"])
def test_failed_login_does_not_reveal_whether_user_exists(client, users, username):
    response = client.post("/auth/token", data={"username": username, "password": "wrong"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect username or password"


def test_expired_token_is_refused(client, users, settings):
    settings.access_token_minutes = -1
    login = client.post("/auth/token", data={"username": "operator", "password": PASSWORD})
    token = login.json()["access_token"]
    response = client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_disabled_user_loses_access_immediately(client, db, users, headers):
    users[Role.OPERATOR].is_active = False
    db.commit()
    assert client.get("/users/me", headers=headers["operator"]).status_code == 401


def test_payments_need_a_login(client):
    assert client.get("/payments").status_code == 401


@pytest.mark.parametrize(
    ("role", "method", "path", "expected"),
    [
        ("auditor", "POST", "/payments", 403),
        ("operator", "GET", "/audit", 403),
        ("operator", "POST", "/users", 403),
        ("auditor", "GET", "/audit", 200),
    ],
)
def test_role_permissions(client, headers, role, method, path, expected):
    assert client.request(method, path, headers=headers[role]).status_code == expected


def test_admin_can_create_users_but_not_twice(client, headers):
    data = {"username": "maryam", "password": "Long-password-1", "role": "operator"}
    assert client.post("/users", json=data, headers=headers["admin"]).status_code == 201
    assert client.post("/users", json=data, headers=headers["admin"]).status_code == 409


def test_production_refuses_development_secrets():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")
