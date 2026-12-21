ADMIN = ("admin", "admin123456")
VIEWER = ("viewer", "viewer12345")
OPERATOR = ("operator", "operator12345")


def _login_api(client, account):
    response = client.post(
        "/api/v1/auth/login",
        data={"username": account[0], "password": account[1]}, follow_redirects=False,
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _login_ui(client, account):
    response = client.post(
        "/login",
        data={"username": account[0], "password": account[1]}, follow_redirects=False,
    )
    assert response.status_code == 303, response.text


def _create_host(client, headers, hostname, ip):
    response = client.post(
        "/api/v1/hosts",
        json={
            "hostname": hostname,
            "ip": ip,
            "ssh_port": 22,
            "username": "devops",
            "auth_type": "password",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_audit_api_permissions(client):
    assert client.get("/api/v1/audit-logs").status_code == 401
    viewer = _login_api(client, VIEWER)
    assert client.get("/api/v1/audit-logs", headers=viewer).status_code == 403
    operator = _login_api(client, OPERATOR)
    assert client.get("/api/v1/audit-logs", headers=operator).status_code == 200


def test_audit_middleware_records_host_actions(client):
    headers = _login_api(client, ADMIN)
    host = _create_host(client, headers, "audit-host", "192.168.152.201")

    patched = client.patch(
        f"/api/v1/hosts/{host['id']}",
        json={"remark": "audit"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text

    deleted = client.delete(f"/api/v1/hosts/{host['id']}", headers=headers)
    assert deleted.status_code == 204, deleted.text

    response = client.get(
        "/api/v1/audit-logs",
        params={"page_size": 100},
        headers=headers,
    )
    assert response.status_code == 200
    items = response.json()["items"]
    by_action = {item["action"]: item for item in items}

    assert "auth.login" in by_action
    assert by_action["auth.login"]["username"] == "admin"
    assert by_action["auth.login"]["result"] == "success"

    assert by_action["host.create"]["resource_type"] == "host"
    assert by_action["host.create"]["username"] == "admin"
    assert by_action["host.create"]["result"] == "success"
    assert by_action["host.create"]["ip"]

    assert by_action["host.update"]["resource_id"] == str(host["id"])
    assert by_action["host.delete"]["resource_id"] == str(host["id"])


def test_audit_login_failure_recorded(client):
    failed = client.post(
        "/api/v1/auth/login",
        data={"username": "admin", "password": "wrong-password"},
    )
    assert failed.status_code == 401

    headers = _login_api(client, ADMIN)
    response = client.get(
        "/api/v1/audit-logs",
        params={"action": "auth.login_failed"},
        headers=headers,
    ).json()
    assert response["total"] == 1
    item = response["items"][0]
    assert item["result"] == "failure"
    assert item["user_id"] is None
    assert item["detail"]["username"] == "admin"
    assert item["detail"]["reason"] == "bad_credentials"


def test_audit_api_filters_and_pagination(client):
    headers = _login_api(client, ADMIN)
    for index in range(3):
        _create_host(
            client,
            headers,
            f"audit-{index}",
            f"192.168.152.{210 + index}",
        )

    first = client.get(
        "/api/v1/audit-logs",
        params={"page": 1, "page_size": 2},
        headers=headers,
    ).json()
    assert first["total"] >= 4
    assert len(first["items"]) == 2

    second = client.get(
        "/api/v1/audit-logs",
        params={"page": 2, "page_size": 2},
        headers=headers,
    ).json()
    assert len(second["items"]) == 2

    created = client.get(
        "/api/v1/audit-logs",
        params={"action": "host.create", "page_size": 50},
        headers=headers,
    ).json()
    assert created["total"] == 3
    assert all(item["action"] == "host.create" for item in created["items"])
    assert all(item["username"] == "admin" for item in created["items"])

    by_type = client.get(
        "/api/v1/audit-logs",
        params={"resource_type": "host"},
        headers=headers,
    ).json()
    assert by_type["total"] == 3

    by_user = client.get(
        "/api/v1/audit-logs",
        params={"user_id": 1, "page_size": 50},
        headers=headers,
    ).json()
    assert by_user["total"] >= 4

    by_keyword = client.get(
        "/api/v1/audit-logs",
        params={"keyword": "host.create"},
        headers=headers,
    ).json()
    assert by_keyword["total"] == 3

    old = client.get(
        "/api/v1/audit-logs",
        params={"end": "2000-01-01T00:00:00"},
        headers=headers,
    ).json()
    assert old["total"] == 0

    future = client.get(
        "/api/v1/audit-logs",
        params={"start": "2000-01-01T00:00:00"},
        headers=headers,
    ).json()
    assert future["total"] >= 4

    assert client.get(
        "/api/v1/audit-logs", params={"page": 0}, headers=headers
    ).status_code == 422
    assert client.get(
        "/api/v1/audit-logs", params={"page_size": 101}, headers=headers
    ).status_code == 422


def test_audit_web_permissions(client):
    response = client.get("/audit", follow_redirects=False)
    assert response.status_code == 303

    _login_ui(client, VIEWER)
    forbidden = client.get("/audit")
    assert forbidden.status_code == 403

    client.post("/logout")
    _login_ui(client, ADMIN)
    allowed = client.get("/audit")
    assert allowed.status_code == 200
    assert "审计日志" in allowed.text
    assert "admin" in allowed.text


def test_audit_web_filters(client):
    _login_ui(client, ADMIN)
    headers = _login_api(client, ADMIN)
    _create_host(client, headers, "audit-web", "192.168.152.222")

    page = client.get("/audit")
    assert page.status_code == 200
    assert "审计日志" in page.text
    assert "新增主机" in page.text
    assert "共 3 条" in page.text

    by_action = client.get("/audit", params={"action": "host.create"})
    assert by_action.status_code == 200
    assert "共 1 条" in by_action.text
    assert "新增主机" in by_action.text

    by_type = client.get("/audit", params={"resource_type": "host"})
    assert by_type.status_code == 200
    assert "共 1 条" in by_type.text

    by_keyword = client.get("/audit", params={"keyword": "admin"})
    assert by_keyword.status_code == 200
    assert "admin" in by_keyword.text

    old = client.get("/audit", params={"end": "2000-01-01T00:00:00"})
    assert old.status_code == 200
    assert "共 0 条" in old.text

    future = client.get("/audit", params={"start": "2000-01-01T00:00:00"})
    assert future.status_code == 200
    assert "共 3 条" in future.text


def test_audit_web_invalid_dates(client):
    _login_ui(client, ADMIN)
    response = client.get("/audit", params={"start": "not-a-date"})
    assert response.status_code == 200
    assert "时间格式不正确" in response.text


def test_audit_web_pagination(client):
    _login_ui(client, ADMIN)
    headers = _login_api(client, ADMIN)
    for index in range(21):
        _create_host(
            client,
            headers,
            f"audit-page-{index}",
            f"192.168.153.{index + 1}",
        )

    first = client.get("/audit")
    assert first.status_code == 200
    assert "共 23 条" in first.text
    assert "下一页" in first.text

    second = client.get("/audit", params={"page": 2})
    assert second.status_code == 200
    assert "上一页" in second.text
    assert "下一页" not in second.text


def test_audit_operator_access(client):
    _login_ui(client, OPERATOR)
    page = client.get("/audit")
    assert page.status_code == 200
    headers = _login_api(client, OPERATOR)
    assert client.get("/api/v1/audit-logs", headers=headers).status_code == 200
