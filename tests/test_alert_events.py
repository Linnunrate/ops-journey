from datetime import datetime

from sqlalchemy import select

from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.user import User


def _make_host(db, hostname="h1", ip="127.0.0.1"):
    host = Host(
        hostname=hostname,
        ip=ip,
        ssh_port=22,
        username="devops",
        auth_type="key",
        status="online",
    )
    db.add(host)
    db.commit()
    db.refresh(host)
    return host


def _make_rule(db, name="CPU 高", severity="P1", metric="cpu_percent"):
    rule = AlertRule(
        name=name,
        metric=metric,
        operator=">=",
        threshold=85,
        duration=2,
        severity=severity,
        silence_minutes=5,
        channels=["dingtalk"],
        enabled=True,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def _make_event(
    db,
    rule,
    host,
    *,
    status="pending",
    value=95.0,
    triggered_at=None,
):
    event = AlertEvent(
        rule_id=rule.id,
        host_id=host.id,
        metric=rule.metric,
        value=value,
        status=status,
        triggered_at=triggered_at or datetime(2026, 1, 1, 12, 0, 0),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def test_list_alerts_filters_and_pagination(client, db, viewer_headers):
    host1 = _make_host(db, "h1", "10.0.0.1")
    host2 = _make_host(db, "h2", "10.0.0.2")
    rule1 = _make_rule(db, "CPU 高", "P1")
    rule2 = _make_rule(db, "磁盘满", "P2", metric="disk_percent")

    e1 = _make_event(db, rule1, host1, triggered_at=datetime(2026, 1, 1, 12, 0, 0))
    e2 = _make_event(
        db,
        rule2,
        host2,
        status="acknowledged",
        value=88.0,
        triggered_at=datetime(2026, 1, 1, 12, 1, 0),
    )
    e3 = _make_event(
        db,
        rule1,
        host1,
        status="resolved",
        value=50.0,
        triggered_at=datetime(2026, 1, 1, 12, 2, 0),
    )

    response = client.get("/api/v1/alerts", headers=viewer_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert [item["id"] for item in body["items"]] == [e3.id, e2.id, e1.id]
    first = body["items"][0]
    assert first["rule_name"] == "CPU 高"
    assert first["severity"] == "P1"
    assert first["hostname"] == "h1"
    assert first["ip"] == "10.0.0.1"

    resolved = client.get(
        "/api/v1/alerts",
        params={"status": "resolved"},
        headers=viewer_headers,
    ).json()
    assert resolved["total"] == 1
    assert resolved["items"][0]["id"] == e3.id

    p2 = client.get(
        "/api/v1/alerts",
        params={"severity": "P2"},
        headers=viewer_headers,
    ).json()
    assert p2["total"] == 1
    assert p2["items"][0]["id"] == e2.id

    by_host = client.get(
        "/api/v1/alerts",
        params={"host_id": host1.id},
        headers=viewer_headers,
    ).json()
    assert by_host["total"] == 2

    by_rule = client.get(
        "/api/v1/alerts",
        params={"rule_id": rule2.id},
        headers=viewer_headers,
    ).json()
    assert by_rule["total"] == 1
    assert by_rule["items"][0]["id"] == e2.id

    page1 = client.get(
        "/api/v1/alerts",
        params={"page": 1, "page_size": 2},
        headers=viewer_headers,
    ).json()
    assert [item["id"] for item in page1["items"]] == [e3.id, e2.id]

    page2 = client.get(
        "/api/v1/alerts",
        params={"page": 2, "page_size": 2},
        headers=viewer_headers,
    ).json()
    assert [item["id"] for item in page2["items"]] == [e1.id]


def test_get_alert_detail_and_permissions(client, db, viewer_headers):
    host = _make_host(db)
    rule = _make_rule(db)
    event = _make_event(db, rule, host)

    assert client.get(f"/api/v1/alerts/{event.id}").status_code == 401

    response = client.get(f"/api/v1/alerts/{event.id}", headers=viewer_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == event.id
    assert body["status"] == "pending"

    missing = client.get("/api/v1/alerts/999999", headers=viewer_headers)
    assert missing.status_code == 404


def test_ack_alert_permissions_and_state(
    client, db, viewer_headers, operator_headers, admin_headers
):
    host = _make_host(db)
    rule = _make_rule(db)
    event = _make_event(db, rule, host)

    assert client.post(f"/api/v1/alerts/{event.id}/ack").status_code == 401

    forbidden = client.post(
        f"/api/v1/alerts/{event.id}/ack",
        headers=viewer_headers,
    )
    assert forbidden.status_code == 403

    acknowledged = client.post(
        f"/api/v1/alerts/{event.id}/ack",
        headers=operator_headers,
    )
    assert acknowledged.status_code == 200, acknowledged.text
    body = acknowledged.json()
    assert body["status"] == "acknowledged"
    assert body["acknowledged_by"] is not None
    assert body["acknowledged_by_name"] == "operator"
    assert body["acknowledged_at"] is not None

    again = client.post(
        f"/api/v1/alerts/{event.id}/ack",
        headers=admin_headers,
    )
    assert again.status_code == 200
    assert again.json()["acknowledged_by_name"] == "operator"


def test_ack_resolved_conflict_and_not_found(client, db, admin_headers):
    host = _make_host(db)
    rule = _make_rule(db)
    event = _make_event(db, rule, host, status="resolved")

    conflict = client.post(
        f"/api/v1/alerts/{event.id}/ack",
        headers=admin_headers,
    )
    assert conflict.status_code == 409

    missing = client.post(
        "/api/v1/alerts/999999/ack",
        headers=admin_headers,
    )
    assert missing.status_code == 404


def test_list_validation(client, viewer_headers):
    assert client.get("/api/v1/alerts").status_code == 401

    for params in (
        {"page": 0},
        {"page_size": 101},
        {"status": "closed"},
        {"severity": "P9"},
    ):
        response = client.get(
            "/api/v1/alerts",
            params=params,
            headers=viewer_headers,
        )
        assert response.status_code == 422, (params, response.text)
