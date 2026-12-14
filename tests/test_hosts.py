def _host_payload(**overrides):
    payload = {
        "hostname": "web-01",
        "ip": "192.168.10.11",
        "username": "devops",
        "auth_type": "password",
        "tags": ["web", "prod"],
        "remark": "test host",
    }
    payload.update(overrides)
    return payload


def test_host_crud(client, admin_headers):
    response = client.post("/api/v1/hosts", json=_host_payload(), headers=admin_headers)
    assert response.status_code == 201, response.text
    host = response.json()
    assert host["hostname"] == "web-01"
    assert host["tags"] == ["web", "prod"]
    assert host["status"] == "unknown"

    host_id = host["id"]
    response = client.get(f"/api/v1/hosts/{host_id}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["ip"] == "192.168.10.11"

    response = client.patch(
        f"/api/v1/hosts/{host_id}",
        json={"hostname": "web-02", "remark": "renamed"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["hostname"] == "web-02"
    assert response.json()["remark"] == "renamed"

    response = client.get("/api/v1/hosts", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 1

    response = client.delete(f"/api/v1/hosts/{host_id}", headers=admin_headers)
    assert response.status_code == 204
    response = client.get(f"/api/v1/hosts/{host_id}", headers=admin_headers)
    assert response.status_code == 404


def test_host_validation_and_permissions(client, admin_headers, viewer_headers):
    response = client.post("/api/v1/hosts", json=_host_payload(), headers=admin_headers)
    assert response.status_code == 201

    response = client.post(
        "/api/v1/hosts",
        json=_host_payload(hostname="web-02", ip="192.168.10.12"),
        headers=admin_headers,
    )
    assert response.status_code == 201

    response = client.post("/api/v1/hosts", json=_host_payload(), headers=admin_headers)
    assert response.status_code == 409

    response = client.post(
        "/api/v1/hosts",
        json=_host_payload(hostname="bad-ip", ip="999.1.1.1"),
        headers=admin_headers,
    )
    assert response.status_code == 422

    response = client.post(
        "/api/v1/hosts",
        json=_host_payload(hostname="viewer-host", ip="192.168.10.13"),
        headers=viewer_headers,
    )
    assert response.status_code == 403

    response = client.get("/api/v1/hosts")
    assert response.status_code == 401


def test_host_filter_by_keyword_and_tag(client, admin_headers):
    for hostname, ip, tags in [
        ("web-01", "192.168.10.21", ["web", "prod"]),
        ("db-01", "192.168.10.22", ["db", "prod"]),
    ]:
        response = client.post(
            "/api/v1/hosts",
            json=_host_payload(hostname=hostname, ip=ip, tags=tags),
            headers=admin_headers,
        )
        assert response.status_code == 201

    response = client.get("/api/v1/hosts?keyword=web", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["hostname"] == "web-01"

    response = client.get("/api/v1/hosts?tag=prod", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 2

    response = client.get("/api/v1/hosts?page_size=1", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 2
    assert len(response.json()["items"]) == 1
