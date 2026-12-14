import io

from sqlalchemy import select

from app.models.host import Host


def _login(client, username="admin", password="admin123456"):
    response = client.post(
        "/api/v1/auth/login",
        data={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_api_import_csv(client, db):
    headers = _login(client)
    content = (
        "hostname,ip,ssh_port,username,auth_type,group,tags,remark\n"
        "api-01,192.168.152.121,22,devops,password,api,\"api,prod\",api host\n"
    )
    response = client.post(
        "/api/v1/hosts/import",
        headers=headers,
        files={"file": ("hosts.csv", content.encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"imported": 1, "total": 1, "errors": []}
    db.expire_all()
    host = db.scalar(select(Host).where(Host.ip == "192.168.152.121"))
    assert host is not None
    assert host.tags == ["api", "prod"]


def test_api_import_validation_errors(client, db):
    headers = _login(client)
    content = (
        "hostname,ip,ssh_port,username\n"
        "bad-01,not-an-ip,22,devops\n"
    )
    response = client.post(
        "/api/v1/hosts/import",
        headers=headers,
        files={"file": ("hosts.csv", content.encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["imported"] == 0
    assert detail["errors"][0]["field"] == "ip"
    db.expire_all()
    assert db.scalar(select(Host.id)) is None


def test_api_import_requires_write_role(client):
    headers = _login(client, "viewer", "viewer12345")
    response = client.post(
        "/api/v1/hosts/import",
        headers=headers,
        files={"file": ("hosts.csv", io.BytesIO(b"hostname,ip,username\n"), "text/csv")},
    )
    assert response.status_code == 403


def test_api_import_requires_login(client):
    response = client.post(
        "/api/v1/hosts/import",
        files={"file": ("hosts.csv", io.BytesIO(b"hostname,ip,username\n"), "text/csv")},
    )
    assert response.status_code == 401
