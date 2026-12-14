def test_group_tree_and_crud(client, admin_headers):
    response = client.post(
        "/api/v1/groups",
        json={"name": "ops-root", "description": "root"},
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    root = response.json()

    response = client.post(
        "/api/v1/groups",
        json={"name": "ops-child", "parent_id": root["id"]},
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    child = response.json()

    response = client.get("/api/v1/groups", headers=admin_headers)
    assert response.status_code == 200
    tree = response.json()
    assert tree == [
        {
            "id": root["id"],
            "name": "ops-root",
            "parent_id": None,
            "description": "root",
            "host_count": 0,
            "children": [
                {
                    "id": child["id"],
                    "name": "ops-child",
                    "parent_id": root["id"],
                    "description": None,
                    "host_count": 0,
                    "children": [],
                }
            ],
        }
    ]

    response = client.get(f"/api/v1/groups/{root['id']}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["children"][0]["name"] == "ops-child"

    response = client.patch(
        f"/api/v1/groups/{child['id']}",
        json={"name": "ops-child-renamed", "description": "renamed"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    assert response.json()["name"] == "ops-child-renamed"

    response = client.delete(f"/api/v1/groups/{child['id']}", headers=admin_headers)
    assert response.status_code == 204
    response = client.delete(f"/api/v1/groups/{root['id']}", headers=admin_headers)
    assert response.status_code == 204
    response = client.get(f"/api/v1/groups/{root['id']}", headers=admin_headers)
    assert response.status_code == 404


def test_group_duplicate_cycle_and_non_empty_delete(client, admin_headers):
    response = client.post("/api/v1/groups", json={"name": "root"}, headers=admin_headers)
    root = response.json()
    response = client.post(
        "/api/v1/groups",
        json={"name": "child", "parent_id": root["id"]},
        headers=admin_headers,
    )
    child = response.json()

    response = client.post("/api/v1/groups", json={"name": "root"}, headers=admin_headers)
    assert response.status_code == 409

    response = client.patch(
        f"/api/v1/groups/{root['id']}",
        json={"parent_id": child["id"]},
        headers=admin_headers,
    )
    assert response.status_code == 400

    response = client.post(
        "/api/v1/hosts",
        json={
            "hostname": "group-host",
            "ip": "192.168.10.31",
            "username": "devops",
            "group_id": child["id"],
        },
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    host_id = response.json()["id"]

    response = client.delete(f"/api/v1/groups/{child['id']}", headers=admin_headers)
    assert response.status_code == 409

    response = client.delete(f"/api/v1/hosts/{host_id}", headers=admin_headers)
    assert response.status_code == 204
    response = client.delete(f"/api/v1/groups/{child['id']}", headers=admin_headers)
    assert response.status_code == 204
    response = client.delete(f"/api/v1/groups/{root['id']}", headers=admin_headers)
    assert response.status_code == 204


def test_group_permissions(client, admin_headers, viewer_headers):
    response = client.post(
        "/api/v1/groups",
        json={"name": "viewer-group"},
        headers=viewer_headers,
    )
    assert response.status_code == 403

    response = client.get("/api/v1/groups", headers=viewer_headers)
    assert response.status_code == 200

    response = client.get("/api/v1/groups")
    assert response.status_code == 401
