def _create_host(client, headers, hostname, ip, tags):
    response = client.post(
        "/api/v1/hosts",
        json={
            "hostname": hostname,
            "ip": ip,
            "username": "devops",
            "tags": tags,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_tag_aggregation(client, admin_headers, viewer_headers):
    _create_host(client, admin_headers, "web-01", "192.168.10.41", ["web", "prod"])
    _create_host(client, admin_headers, "web-02", "192.168.10.42", ["web"])
    _create_host(client, admin_headers, "db-01", "192.168.10.43", ["db", "prod"])

    response = client.get("/api/v1/tags", headers=admin_headers)
    assert response.status_code == 200
    assert response.json() == [
        {"name": "db", "host_count": 1},
        {"name": "prod", "host_count": 2},
        {"name": "web", "host_count": 2},
    ]

    response = client.get("/api/v1/tags", headers=viewer_headers)
    assert response.status_code == 200
    assert len(response.json()) == 3

    response = client.get("/api/v1/hosts?tag=web", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["total"] == 2
