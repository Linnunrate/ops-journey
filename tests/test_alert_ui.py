from datetime import datetime

from sqlalchemy import select

from app.core.config import settings
from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.user import User

ADMIN = ("admin", "admin123456")
VIEWER = ("viewer", "viewer12345")


def _login_ui(client, who=ADMIN):
    username, password = who
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/assets"


def _api_headers(client, who=ADMIN):
    username, password = who
    response = client.post(
        "/api/v1/auth/login",
        data={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _create_rule(client, headers, **overrides):
    data = {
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
    data.update(overrides)
    response = client.post("/api/v1/alert-rules", json=data, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def _create_host(db, hostname, ip):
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


def _create_event(
    db,
    *,
    rule_id,
    host_id,
    metric="cpu_percent",
    value=92.0,
    status="pending",
    acknowledged_by=None,
    acknowledged_at=None,
):
    event = AlertEvent(
        rule_id=rule_id,
        host_id=host_id,
        metric=metric,
        value=value,
        status=status,
        triggered_at=datetime.now(),
        acknowledged_by=acknowledged_by,
        acknowledged_at=acknowledged_at,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def test_alerts_page_requires_login_and_channels(client, monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "")
    monkeypatch.setattr(settings, "wecom_webhook", "")

    unauth = client.get("/alerts", follow_redirects=False)
    assert unauth.status_code == 303
    assert unauth.headers["location"] == "/login"

    _login_ui(client)
    page = client.get("/alerts")
    assert page.status_code == 200
    assert "告警中心" in page.text
    assert "当前未配置钉钉/企微 Webhook" in page.text


def test_empty_alerts_page(client):
    _login_ui(client)
    page = client.get("/alerts")
    assert page.status_code == 200
    assert "暂无告警事件" in page.text
    assert "还没有告警规则" in page.text
    assert "新建规则" in page.text


def test_alerts_page_filters_events(client, db):
    headers = _api_headers(client)
    rule1 = _create_rule(client, headers, name="P1 CPU", severity="P1")
    rule2 = _create_rule(
        client,
        headers,
        name="P2 磁盘",
        metric="disk_percent",
        severity="P2",
    )
    host_a = _create_host(db, "host-a", "10.0.0.11")
    host_b = _create_host(db, "host-b", "10.0.0.12")
    host_c = _create_host(db, "host-c", "10.0.0.13")

    _create_event(db, rule_id=rule1["id"], host_id=host_a.id, status="pending")
    _create_event(
        db,
        rule_id=rule2["id"],
        host_id=host_b.id,
        metric="disk_percent",
        value=90.0,
        status="acknowledged",
    )
    _create_event(db, rule_id=rule1["id"], host_id=host_c.id, status="resolved")

    _login_ui(client)

    all_page = client.get("/alerts").text
    assert "host-a" in all_page
    assert "host-b" in all_page
    assert "host-c" in all_page

    pending = client.get("/alerts?status=pending").text
    assert "host-a" in pending
    assert "host-b" not in pending
    assert "host-c" not in pending

    p1 = client.get("/alerts?severity=P1").text
    assert "host-a" in p1
    assert "host-c" in p1
    assert "host-b" not in p1

    rule1_page = client.get(f"/alerts?rule_id={rule1['id']}").text
    assert "host-a" in rule1_page
    assert "host-c" in rule1_page
    assert "host-b" not in rule1_page


def test_new_rule_form_and_validation(client, db):
    _login_ui(client)

    page = client.get("/alerts/rules/new")
    assert page.status_code == 200
    assert "新建告警规则" in page.text
    assert "CPU 使用率" in page.text

    invalid = client.post(
        "/alerts/rules/new",
        data={
            "name": "CPU 高",
            "metric": "cpu_percent",
            "operator": ">=",
            "threshold": "abc",
            "duration": "2",
            "severity": "P1",
            "silence_minutes": "5",
            "channels": ["dingtalk"],
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert invalid.status_code == 200
    assert "必须是数字" in invalid.text
    assert "CPU 高" in invalid.text

    created = client.post(
        "/alerts/rules/new",
        data={
            "name": "CPU 高",
            "metric": "cpu_percent",
            "operator": ">=",
            "threshold": "90",
            "duration": "2",
            "severity": "P1",
            "silence_minutes": "5",
            "channels": ["dingtalk"],
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert created.headers["location"] == "/alerts?msg=created"

    page = client.get("/alerts?msg=created")
    assert "告警规则已创建" in page.text
    assert "CPU 高" in page.text

    db.rollback()
    rule = db.scalar(select(AlertRule).where(AlertRule.name == "CPU 高"))
    assert rule is not None
    assert rule.threshold == 90
    assert rule.channels == ["dingtalk"]


def test_edit_toggle_delete_rule(client, db):
    headers = _api_headers(client)
    rule = _create_rule(client, headers, name="CPU 高")
    rule_id = rule["id"]

    _login_ui(client)

    edit_page = client.get(f"/alerts/rules/{rule_id}/edit")
    assert edit_page.status_code == 200
    assert "编辑告警规则" in edit_page.text
    assert "CPU 高" in edit_page.text

    updated = client.post(
        f"/alerts/rules/{rule_id}/edit",
        data={
            "name": "磁盘使用率过高",
            "metric": "disk_percent",
            "operator": ">",
            "threshold": "80",
            "duration": "1",
            "severity": "P2",
            "silence_minutes": "10",
            "channels": ["wecom"],
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert updated.status_code == 303
    assert updated.headers["location"] == "/alerts?msg=updated"

    db.rollback()
    row = db.get(AlertRule, rule_id)
    assert row.name == "磁盘使用率过高"
    assert row.metric == "disk_percent"
    assert row.channels == ["wecom"]
    assert row.enabled is True

    toggled = client.post(
        f"/alerts/rules/{rule_id}/toggle",
        follow_redirects=False,
    )
    assert toggled.status_code == 303
    assert toggled.headers["location"] == "/alerts?msg=disabled"

    db.rollback()
    assert db.get(AlertRule, rule_id).enabled is False

    deleted = client.post(
        f"/alerts/rules/{rule_id}/delete",
        follow_redirects=False,
    )
    assert deleted.status_code == 303
    assert deleted.headers["location"] == "/alerts?msg=deleted"

    db.rollback()
    assert db.get(AlertRule, rule_id) is None


def test_viewer_is_read_only_on_alert_pages(client, db):
    headers = _api_headers(client)
    rule = _create_rule(client, headers)
    host = _create_host(db, "viewer-host", "10.0.0.21")
    event = _create_event(db, rule_id=rule["id"], host_id=host.id)

    _login_ui(client, VIEWER)

    page = client.get("/alerts")
    assert page.status_code == 200
    assert "只读角色" in page.text
    assert "新建规则" not in page.text
    assert "确认告警" not in page.text
    assert "编辑" not in page.text
    assert "/delete" not in page.text
    assert "/toggle" not in page.text

    assert client.get("/alerts/rules/new").status_code == 403
    assert (
        client.post(
            "/alerts/rules/new",
            data={
                "name": "x",
                "metric": "cpu_percent",
                "operator": ">=",
                "threshold": "80",
                "duration": "1",
                "severity": "P2",
                "silence_minutes": "5",
                "enabled": "1",
            },
        ).status_code
        == 403
    )
    assert client.post(f"/alerts/rules/{rule['id']}/toggle").status_code == 403
    assert client.post(f"/alerts/rules/{rule['id']}/delete").status_code == 403
    assert client.post(f"/alerts/events/{event.id}/ack").status_code == 403

    db.rollback()
    assert db.get(AlertRule, rule["id"]).enabled is True
    assert db.get(AlertEvent, event.id).status == "pending"


def test_ack_event(client, db):
    headers = _api_headers(client)
    rule = _create_rule(client, headers)
    host = _create_host(db, "ack-host", "10.0.0.22")
    event = _create_event(db, rule_id=rule["id"], host_id=host.id)

    _login_ui(client)

    page = client.get("/alerts")
    assert "未确认" in page.text
    assert "确认告警" in page.text

    acked = client.post(
        f"/alerts/events/{event.id}/ack",
        follow_redirects=False,
    )
    assert acked.status_code == 303
    assert acked.headers["location"] == "/alerts?msg=acked"

    db.rollback()
    admin = db.scalar(select(User).where(User.username == "admin"))
    row = db.get(AlertEvent, event.id)
    assert row.status == "acknowledged"
    assert row.acknowledged_by == admin.id
    assert row.acknowledged_at is not None

    page = client.get("/alerts")
    assert "已确认" in page.text
    assert "admin" in page.text

    resolved = _create_event(
        db,
        rule_id=rule["id"],
        host_id=host.id,
        status="resolved",
    )
    again = client.post(
        f"/alerts/events/{resolved.id}/ack",
        follow_redirects=False,
    )
    assert again.status_code == 303
    assert again.headers["location"] == "/alerts?msg=resolved"

    db.rollback()
    row = db.get(AlertEvent, resolved.id)
    assert row.status == "resolved"
    assert row.acknowledged_by is None


def test_alert_not_found_pages(client):
    _login_ui(client)

    assert client.get("/alerts/rules/999999/edit").status_code == 404
    assert (
        client.post(
            "/alerts/rules/999999/edit",
            data={
                "name": "x",
                "metric": "cpu_percent",
                "operator": ">=",
                "threshold": "80",
                "duration": "1",
                "severity": "P2",
                "silence_minutes": "5",
                "enabled": "1",
            },
        ).status_code
        == 404
    )
    assert client.post("/alerts/rules/999999/toggle").status_code == 404
    assert client.post("/alerts/rules/999999/delete").status_code == 404
    assert client.post("/alerts/events/999999/ack").status_code == 404

