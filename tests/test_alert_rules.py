import pytest
from pydantic import ValidationError

from app.schemas.alert import AlertRuleCreate

VALID = {
    "name": "CPU 使用率过高",
    "metric": "cpu_percent",
    "operator": ">=",
    "threshold": 85,
    "duration": 2,
    "severity": "P1",
    "silence_minutes": 5,
    "channels": ["dingtalk"],
    "enabled": True,
}


def _payload(**overrides):
    data = dict(VALID)
    data.update(overrides)
    return data


def _create(client, headers, **overrides):
    response = client.post(
        "/api/v1/alert-rules",
        json=_payload(**overrides),
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_schema_defaults_and_trim():
    rule = AlertRuleCreate(**_payload(name="  CPU 高  "))
    assert rule.name == "CPU 高"
    assert rule.channels == ["dingtalk"]
    assert rule.severity == "P1"
    assert rule.duration == 2
    assert rule.silence_minutes == 5
    assert rule.enabled is True

    defaults = AlertRuleCreate(
        name="默认值",
        metric="cpu_percent",
        operator=">=",
        threshold=80,
    )
    assert defaults.duration == 1
    assert defaults.severity == "P2"
    assert defaults.silence_minutes == 5
    assert defaults.channels == ["dingtalk"]
    assert defaults.enabled is True


def test_schema_invalid_enums():
    for field, value in (
        ("operator", "!="),
        ("metric", "foo_metric"),
        ("severity", "P9"),
    ):
        with pytest.raises(ValidationError):
            AlertRuleCreate(**_payload(**{field: value}))


def test_schema_invalid_values():
    for payload in (
        _payload(name="   "),
        _payload(channels=["sms"]),
        _payload(channels=[]),
        _payload(duration=0),
        _payload(duration=61),
        _payload(silence_minutes=1441),
        _payload(threshold=-1),
    ):
        with pytest.raises(ValidationError):
            AlertRuleCreate(**payload)


def test_create_rule_defaults(client, admin_headers):
    rule = _create(client, admin_headers)
    assert rule["id"] >= 1
    assert rule["name"] == "CPU 使用率过高"
    assert rule["metric"] == "cpu_percent"
    assert rule["operator"] == ">="
    assert rule["threshold"] == 85
    assert rule["duration"] == 2
    assert rule["severity"] == "P1"
    assert rule["silence_minutes"] == 5
    assert rule["channels"] == ["dingtalk"]
    assert rule["enabled"] is True


def test_create_rule_permissions(client, viewer_headers, operator_headers):
    unauthenticated = client.post("/api/v1/alert-rules", json=_payload())
    assert unauthenticated.status_code == 401

    forbidden = client.post(
        "/api/v1/alert-rules",
        json=_payload(),
        headers=viewer_headers,
    )
    assert forbidden.status_code == 403

    allowed = client.post(
        "/api/v1/alert-rules",
        json=_payload(),
        headers=operator_headers,
    )
    assert allowed.status_code == 201, allowed.text


def test_create_rule_validation(client, admin_headers):
    cases = [
        _payload(operator="!="),
        _payload(metric="foo"),
        _payload(severity="P9"),
        _payload(),
        _payload(unknown_field=1),
    ]
    cases[3]["name"] = "   "

    for payload in cases:
        response = client.post(
            "/api/v1/alert-rules",
            json=payload,
            headers=admin_headers,
        )
        assert response.status_code == 422, (payload, response.text)

    missing = dict(VALID)
    missing.pop("operator")
    response = client.post(
        "/api/v1/alert-rules",
        json=missing,
        headers=admin_headers,
    )
    assert response.status_code == 422


def test_list_rules_pagination_and_filters(client, admin_headers):
    created = [
        _create(client, admin_headers, name="CPU 高", enabled=True),
        _create(client, admin_headers, name="磁盘满", enabled=False),
        _create(client, admin_headers, name="内存高", enabled=True),
    ]
    ids = [item["id"] for item in created]

    page1 = client.get(
        "/api/v1/alert-rules",
        params={"page": 1, "page_size": 2},
        headers=admin_headers,
    )
    assert page1.status_code == 200
    body = page1.json()
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 2
    assert [item["id"] for item in body["items"]] == [ids[2], ids[1]]

    page2 = client.get(
        "/api/v1/alert-rules",
        params={"page": 2, "page_size": 2},
        headers=admin_headers,
    ).json()
    assert [item["id"] for item in page2["items"]] == [ids[0]]

    keyword = client.get(
        "/api/v1/alert-rules",
        params={"keyword": "磁盘"},
        headers=admin_headers,
    ).json()
    assert keyword["total"] == 1
    assert keyword["items"][0]["name"] == "磁盘满"

    disabled = client.get(
        "/api/v1/alert-rules",
        params={"enabled": "false"},
        headers=admin_headers,
    ).json()
    assert disabled["total"] == 1
    assert disabled["items"][0]["enabled"] is False

    enabled = client.get(
        "/api/v1/alert-rules",
        params={"enabled": "true"},
        headers=admin_headers,
    ).json()
    assert enabled["total"] == 2


def test_get_rule_permissions_and_not_found(client, admin_headers, viewer_headers):
    rule = _create(client, admin_headers)
    rule_id = rule["id"]

    response = client.get(f"/api/v1/alert-rules/{rule_id}", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["id"] == rule_id

    viewer = client.get(f"/api/v1/alert-rules/{rule_id}", headers=viewer_headers)
    assert viewer.status_code == 200

    unauth = client.get(f"/api/v1/alert-rules/{rule_id}")
    assert unauth.status_code == 401

    missing = client.get("/api/v1/alert-rules/999999", headers=admin_headers)
    assert missing.status_code == 404


def test_patch_rule(client, admin_headers, operator_headers):
    rule = _create(client, admin_headers)
    rule_id = rule["id"]

    response = client.patch(
        f"/api/v1/alert-rules/{rule_id}",
        json={"threshold": 90, "severity": "P2", "enabled": False},
        headers=operator_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["threshold"] == 90
    assert body["severity"] == "P2"
    assert body["enabled"] is False
    assert body["name"] == rule["name"]

    empty = client.patch(
        f"/api/v1/alert-rules/{rule_id}",
        json={},
        headers=admin_headers,
    )
    assert empty.status_code == 200
    assert empty.json()["threshold"] == 90


def test_patch_rule_validation(client, admin_headers):
    rule = _create(client, admin_headers)
    rule_id = rule["id"]

    for payload in (
        {"threshold": None},
        {"channels": None},
        {"name": "   "},
        {"operator": "!="},
        {"unknown": 1},
    ):
        response = client.patch(
            f"/api/v1/alert-rules/{rule_id}",
            json=payload,
            headers=admin_headers,
        )
        assert response.status_code == 422, (payload, response.text)


def test_patch_rule_not_found(client, admin_headers):
    response = client.patch(
        "/api/v1/alert-rules/999999",
        json={"enabled": False},
        headers=admin_headers,
    )
    assert response.status_code == 404


def test_delete_rule(client, admin_headers, viewer_headers, operator_headers):
    rule = _create(client, admin_headers)
    rule_id = rule["id"]

    forbidden = client.delete(
        f"/api/v1/alert-rules/{rule_id}",
        headers=viewer_headers,
    )
    assert forbidden.status_code == 403

    deleted = client.delete(
        f"/api/v1/alert-rules/{rule_id}",
        headers=operator_headers,
    )
    assert deleted.status_code == 204

    missing = client.get(
        f"/api/v1/alert-rules/{rule_id}",
        headers=admin_headers,
    )
    assert missing.status_code == 404

    again = client.delete(
        f"/api/v1/alert-rules/{rule_id}",
        headers=admin_headers,
    )
    assert again.status_code == 404


def test_list_auth_and_pagination_validation(client, admin_headers):
    assert client.get("/api/v1/alert-rules").status_code == 401

    bad_page = client.get(
        "/api/v1/alert-rules",
        params={"page": 0},
        headers=admin_headers,
    )
    assert bad_page.status_code == 422

    bad_size = client.get(
        "/api/v1/alert-rules",
        params={"page_size": 101},
        headers=admin_headers,
    )
    assert bad_size.status_code == 422


def test_channels_validation_via_api(client, admin_headers):
    wecom = _create(client, admin_headers, channels=["wecom"])
    assert wecom["channels"] == ["wecom"]

    empty = client.post(
        "/api/v1/alert-rules",
        json=_payload(channels=[]),
        headers=admin_headers,
    )
    assert empty.status_code == 422

    invalid = client.post(
        "/api/v1/alert-rules",
        json=_payload(channels=["sms"]),
        headers=admin_headers,
    )
    assert invalid.status_code == 422


def test_create_disabled_and_list_order(client, admin_headers):
    first = _create(client, admin_headers, name="规则一", enabled=False)
    second = _create(client, admin_headers, name="规则二", enabled=False)

    response = client.get(
        "/api/v1/alert-rules",
        params={"enabled": "false"},
        headers=admin_headers,
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [item["id"] for item in body["items"]] == [second["id"], first["id"]]

    patch = client.patch(
        f"/api/v1/alert-rules/{first['id']}",
        json={"enabled": True},
        headers=admin_headers,
    )
    assert patch.status_code == 200
    assert patch.json()["enabled"] is True
