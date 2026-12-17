from datetime import datetime

import httpx
import pytest

from app.core.config import settings
from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.metric import Metric
from app.services import notification_service
from app.services.alert_evaluator import evaluate_rules
from app.services.notification_service import (
    notify_alert_event,
    notify_recovery_event,
    send_webhook,
)


class FakeResponse:
    def __init__(self, status_code=200):
        self.status_code = status_code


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


def _make_rule(db, channels=None, duration=1, silence_minutes=5):
    rule = AlertRule(
        name="CPU 高",
        metric="cpu_percent",
        operator=">=",
        threshold=85,
        duration=duration,
        severity="P1",
        silence_minutes=silence_minutes,
        channels=channels or ["dingtalk"],
        enabled=True,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def _make_event(db, rule, host):
    event = AlertEvent(
        rule_id=rule.id,
        host_id=host.id,
        metric=rule.metric,
        value=95.0,
        status="pending",
        triggered_at=datetime(2026, 1, 1, 12, 0, 0),
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def test_send_webhook_dingtalk(monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "https://dingtalk.test/robot")
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse(200)

    monkeypatch.setattr(notification_service.httpx, "post", fake_post)

    result = send_webhook("dingtalk", "标题", "正文")
    assert result.ok is True
    assert result.skipped is False
    assert result.status_code == 200

    url, kwargs = calls[0]
    assert url == "https://dingtalk.test/robot"
    assert kwargs["timeout"] == 10.0
    assert kwargs["json"] == {
        "msgtype": "markdown",
        "markdown": {"title": "标题", "text": "正文"},
    }


def test_send_webhook_wecom(monkeypatch):
    monkeypatch.setattr(settings, "wecom_webhook", "https://wecom.test/robot")
    calls = []

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse(200)

    monkeypatch.setattr(notification_service.httpx, "post", fake_post)

    result = send_webhook("wecom", "标题", "正文")
    assert result.ok is True
    url, kwargs = calls[0]
    assert url == "https://wecom.test/robot"
    assert kwargs["json"] == {
        "msgtype": "markdown",
        "markdown": {"content": "正文"},
    }


def test_send_webhook_skipped_without_url(monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "")

    def fail_post(*args, **kwargs):
        raise AssertionError("should not send when webhook is empty")

    monkeypatch.setattr(notification_service.httpx, "post", fail_post)

    result = send_webhook("dingtalk", "标题", "正文")
    assert result.ok is False
    assert result.skipped is True


def test_send_webhook_http_error(monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "https://dingtalk.test/robot")
    monkeypatch.setattr(
        notification_service.httpx,
        "post",
        lambda url, **kwargs: FakeResponse(500),
    )

    result = send_webhook("dingtalk", "标题", "正文")
    assert result.ok is False
    assert result.status_code == 500
    assert result.error == "HTTP 500"


def test_send_webhook_exception(monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "https://dingtalk.test/robot")

    def raise_post(url, **kwargs):
        raise httpx.ConnectError("boom")

    monkeypatch.setattr(notification_service.httpx, "post", raise_post)

    result = send_webhook("dingtalk", "标题", "正文")
    assert result.ok is False
    assert result.error == "boom"


def test_notify_alert_and_recovery_multiple_channels(db, monkeypatch):
    monkeypatch.setattr(settings, "dingtalk_webhook", "https://dingtalk.test/robot")
    monkeypatch.setattr(settings, "wecom_webhook", "https://wecom.test/robot")
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResponse(200)

    monkeypatch.setattr(notification_service.httpx, "post", fake_post)

    host = _make_host(db)
    rule = _make_rule(db, channels=["dingtalk", "wecom"])
    event = _make_event(db, rule, host)

    results = notify_alert_event(event, rule, host)
    assert [item.ok for item in results] == [True, True]
    assert len(calls) == 2

    recovery = notify_recovery_event(event, rule, host)
    assert [item.ok for item in recovery] == [True, True]
    assert len(calls) == 4


def test_evaluate_rules_triggers_notifications(db, monkeypatch):
    calls = {"alert": 0, "recovery": 0}

    def fake_alert(event, rule, host):
        calls["alert"] += 1

    def fake_recovery(event, rule, host):
        calls["recovery"] += 1

    monkeypatch.setattr(
        "app.services.alert_evaluator.notify_alert_event",
        fake_alert,
    )
    monkeypatch.setattr(
        "app.services.alert_evaluator.notify_recovery_event",
        fake_recovery,
    )

    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    rule = _make_rule(db, duration=1)
    db.add(
        Metric(
            host_id=host.id,
            metric="cpu_percent",
            value=95.0,
            collected_at=base,
        )
    )
    db.commit()

    evaluate_rules(db, now=base)
    assert calls == {"alert": 1, "recovery": 0}

    db.add(
        Metric(
            host_id=host.id,
            metric="cpu_percent",
            value=50.0,
            collected_at=base,
        )
    )
    db.commit()

    evaluate_rules(db, now=base)
    assert calls == {"alert": 1, "recovery": 1}
