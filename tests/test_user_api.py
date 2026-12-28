import json

ADMIN = ("admin", "admin123456")
OPERATOR = ("operator", "operator12345")
VIEWER = ("viewer", "viewer12345")


def _api_login(client, account):
    username, password = account
    response = client.post(
        "/api/v1/auth/login",
        data={"username": username, "password": password},
    )
    return response


def _api_headers(client, account):
    response = _api_login(client, account)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _users(client, admin_headers):
    response = client.get("/api/v1/auth/users", headers=admin_headers)
    assert response.status_code == 200, response.text
    return {user["username"]: user for user in response.json()}


def _audit_response(client, admin_headers, action: str | None = None):
    params = {"page_size": 100}
    if action is not None:
        params["action"] = action
    response = client.get("/api/v1/audit-logs", params=params, headers=admin_headers)
    assert response.status_code == 200, response.text
    return response


def _assert_validation_error_redacted(response, secret: str):
    assert response.status_code == 422, response.text
    assert secret not in response.text
    detail = response.json()["detail"]
    assert all("input" not in error for error in detail)


def test_user_management_writes_require_admin(client, admin_headers):
    operator_headers = _api_headers(client, OPERATOR)
    viewer_headers = _api_headers(client, VIEWER)
    operator_id = _users(client, admin_headers)["operator"]["id"]

    for headers in (None, operator_headers, viewer_headers):
        expected = 401 if headers is None else 403
        patch = client.patch(
            f"/api/v1/auth/users/{operator_id}",
            json={"role": "viewer"},
            headers=headers,
        )
        reset = client.post(
            f"/api/v1/auth/users/{operator_id}/reset-password",
            json={"password": "new-pass-123"},
            headers=headers,
        )
        assert patch.status_code == expected
        assert reset.status_code == expected

    assert _users(client, admin_headers)["operator"]["role"] == "operator"
    assert _api_login(client, OPERATOR).status_code == 200
    assert _api_login(client, VIEWER).status_code == 200
    assert _audit_response(client, admin_headers, "user.update").json()["total"] == 0
    assert _audit_response(client, admin_headers, "user.password_reset").json()["total"] == 0


def test_create_user_audits_once_and_duplicate_adds_no_audit(client, admin_headers):
    payload = {
        "username": "api-user",
        "password": "api-pass-123",
        "role": "operator",
    }

    created = client.post("/api/v1/auth/users", json=payload, headers=admin_headers)
    assert created.status_code == 201, created.text
    user = created.json()
    assert user["username"] == "api-user"
    assert user["role"] == "operator"
    assert "password" not in user
    assert "password_hash" not in user

    duplicate = client.post("/api/v1/auth/users", json=payload, headers=admin_headers)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "用户名已存在"

    audit = _audit_response(client, admin_headers, "user.create")
    data = audit.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert item["resource_type"] == "user"
    assert item["resource_id"] == str(user["id"])
    assert item["username"] == "admin"
    assert item["result"] == "success"
    assert item["detail"] == {
        "username": "api-user",
        "role": "operator",
        "is_active": True,
    }
    assert payload["password"] not in audit.text


def test_patch_role_updates_existing_token_permissions_and_audits_once(
    client, admin_headers
):
    operator_headers = _api_headers(client, OPERATOR)
    operator_id = _users(client, admin_headers)["operator"]["id"]

    updated = client.patch(
        f"/api/v1/auth/users/{operator_id}",
        json={"role": "viewer"},
        headers=admin_headers,
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["role"] == "viewer"
    assert updated.json()["is_active"] is True

    denied = client.post(
        "/api/v1/hosts",
        json={
            "hostname": "former-operator-host",
            "ip": "192.168.152.123",
            "username": "devops",
        },
        headers=operator_headers,
    )
    assert denied.status_code == 403

    audit = _audit_response(client, admin_headers, "user.update").json()
    assert audit["total"] == 1
    item = audit["items"][0]
    assert item["resource_id"] == str(operator_id)
    assert item["username"] == "admin"
    assert item["detail"] == {
        "username": "operator",
        "changes": {"role": {"from": "operator", "to": "viewer"}},
    }


def test_deactivation_blocks_login_and_existing_token_until_reenabled(
    client, admin_headers
):
    viewer_headers = _api_headers(client, VIEWER)
    viewer_id = _users(client, admin_headers)["viewer"]["id"]

    disabled = client.patch(
        f"/api/v1/auth/users/{viewer_id}",
        json={"is_active": False},
        headers=admin_headers,
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["is_active"] is False
    assert disabled.json()["role"] == "viewer"

    assert (
        client.get("/api/v1/auth/me", headers=viewer_headers).status_code == 401
    )
    blocked_login = _api_login(client, VIEWER)
    assert blocked_login.status_code == 403
    assert blocked_login.json()["detail"] == "User is inactive"

    enabled = client.patch(
        f"/api/v1/auth/users/{viewer_id}",
        json={"is_active": True},
        headers=admin_headers,
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["is_active"] is True
    assert client.get("/api/v1/auth/me", headers=viewer_headers).status_code == 200
    assert _api_login(client, VIEWER).status_code == 200

    audit = _audit_response(client, admin_headers, "user.update").json()
    assert audit["total"] == 2
    by_id = {item["id"]: item for item in audit["items"]}
    details = sorted(
        (by_id[item_id]["detail"]["changes"] for item_id in by_id),
        key=lambda changes: changes["is_active"]["to"],
    )
    assert details == [
        {"is_active": {"from": True, "to": False}},
        {"is_active": {"from": False, "to": True}},
    ]


def test_patch_role_and_activation_together_audits_both_changes(
    client, admin_headers
):
    operator_id = _users(client, admin_headers)["operator"]["id"]

    updated = client.patch(
        f"/api/v1/auth/users/{operator_id}",
        json={"role": "viewer", "is_active": False},
        headers=admin_headers,
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["role"] == "viewer"
    assert updated.json()["is_active"] is False
    audit = _audit_response(client, admin_headers, "user.update").json()
    assert audit["total"] == 1
    assert audit["items"][0]["detail"] == {
        "username": "operator",
        "changes": {
            "role": {"from": "operator", "to": "viewer"},
            "is_active": {"from": True, "to": False},
        },
    }


def test_patch_validation_404_and_self_protection(client, admin_headers):
    users = _users(client, admin_headers)
    admin_id = users["admin"]["id"]
    operator_id = users["operator"]["id"]

    for payload in ({}, {"role": "owner"}, {"is_active": "maybe"}):
        response = client.patch(
            f"/api/v1/auth/users/{operator_id}",
            json=payload,
            headers=admin_headers,
        )
        assert response.status_code == 422

    missing = client.patch(
        "/api/v1/auth/users/999999",
        json={"is_active": False},
        headers=admin_headers,
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "用户不存在"

    for payload in ({"role": "viewer"}, {"is_active": False}):
        conflict = client.patch(
            f"/api/v1/auth/users/{admin_id}",
            json=payload,
            headers=admin_headers,
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"] == "不能停用或降级当前登录账号"

    current = _users(client, admin_headers)["admin"]
    assert current["role"] == "admin"
    assert current["is_active"] is True
    assert _audit_response(client, admin_headers, "user.update").json()["total"] == 0


def test_reset_password_204_changes_login_and_audits_without_secret(
    client, admin_headers
):
    existing_operator_headers = _api_headers(client, OPERATOR)
    operator_id = _users(client, admin_headers)["operator"]["id"]
    new_password = "reset-api-pass-456"

    reset = client.post(
        f"/api/v1/auth/users/{operator_id}/reset-password",
        json={"password": new_password},
        headers=admin_headers,
    )
    assert reset.status_code == 204
    assert reset.content == b""

    assert _api_login(client, OPERATOR).status_code == 401
    assert _api_login(client, ("operator", new_password)).status_code == 200
    # Known limitation documented in the UI: existing JWTs survive a reset.
    assert (
        client.get("/api/v1/auth/me", headers=existing_operator_headers).status_code
        == 200
    )

    short_password = "ZQ7!abc"
    too_short = client.post(
        f"/api/v1/auth/users/{operator_id}/reset-password",
        json={"password": short_password},
        headers=admin_headers,
    )
    _assert_validation_error_redacted(too_short, short_password)
    missing = client.post(
        "/api/v1/auth/users/999999/reset-password",
        json={"password": new_password},
        headers=admin_headers,
    )
    assert missing.status_code == 404

    audit = _audit_response(client, admin_headers, "user.password_reset")
    data = audit.json()
    assert data["total"] == 1
    item = data["items"][0]
    assert item["resource_id"] == str(operator_id)
    assert item["username"] == "admin"
    assert item["detail"] == {"username": "operator"}
    serialized = json.dumps(data)
    assert new_password not in serialized
    assert "password_hash" not in serialized


def test_validation_errors_never_echo_passwords(client, admin_headers):
    secret = "ValidatorSecret!123"
    operator_id = _users(client, admin_headers)["operator"]["id"]
    reset_url = f"/api/v1/auth/users/{operator_id}/reset-password"
    cases = (
        ("POST", "/api/v1/auth/login/json", {"json": {"password": secret}}),
        ("POST", "/api/v1/auth/login", {"data": {"password": secret}}),
        ("POST", reset_url, {"json": {"new_password": secret}}),
        (
            "PATCH",
            f"/api/v1/auth/users/{operator_id}",
            {"json": {"password": secret}},
        ),
    )

    for method, url, request_kwargs in cases:
        response = client.request(
            method,
            url,
            headers=admin_headers,
            **request_kwargs,
        )
        _assert_validation_error_redacted(response, secret)

    malformed = client.post(
        reset_url,
        content='{"password": "' + secret + '"',
        headers={**admin_headers, "Content-Type": "application/json"},
    )
    _assert_validation_error_redacted(malformed, secret)
