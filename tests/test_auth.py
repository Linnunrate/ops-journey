def test_login_and_me(client):
    response = client.post(
        "/api/v1/auth/login",
        data={"username": "admin", "password": "admin123456"},
    )
    assert response.status_code == 200
    token = response.json()["access_token"]
    assert token

    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["username"] == "admin"
    assert response.json()["role"] == "admin"


def test_login_rejects_bad_password(client):
    response = client.post(
        "/api/v1/auth/login",
        data={"username": "admin", "password": "wrong-password"},
    )

    assert response.status_code == 401


def test_protected_route_requires_token(client):
    response = client.get("/api/v1/auth/me")

    assert response.status_code == 401


def test_role_permissions(client, admin_headers, viewer_headers):
    response = client.get("/api/v1/auth/users", headers=viewer_headers)
    assert response.status_code == 403

    response = client.get("/api/v1/auth/users", headers=admin_headers)
    assert response.status_code == 200
    assert [user["username"] for user in response.json()] == [
        "admin",
        "operator",
        "viewer",
    ]


def test_admin_can_create_user(client, admin_headers):
    payload = {
        "username": "audit-user",
        "password": "audit-pass-123",
        "role": "viewer",
    }

    response = client.post("/api/v1/auth/users", json=payload, headers=admin_headers)
    assert response.status_code == 201
    assert response.json()["username"] == "audit-user"
    assert response.json()["role"] == "viewer"

    response = client.post("/api/v1/auth/users", json=payload, headers=admin_headers)
    assert response.status_code == 409

    response = client.post(
        "/api/v1/auth/login",
        data={"username": "audit-user", "password": "audit-pass-123"},
    )
    assert response.status_code == 200


def test_operator_can_write_assets_but_not_manage_users(client, operator_headers):
    response = client.post(
        "/api/v1/hosts",
        json={
            "hostname": "operator-host",
            "ip": "192.168.10.51",
            "username": "devops",
        },
        headers=operator_headers,
    )
    assert response.status_code == 201, response.text

    response = client.post(
        "/api/v1/groups",
        json={"name": "operator-group"},
        headers=operator_headers,
    )
    assert response.status_code == 201, response.text

    response = client.get("/api/v1/auth/users", headers=operator_headers)
    assert response.status_code == 403
