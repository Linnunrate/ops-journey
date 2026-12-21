from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import delete, select

from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.metric import Metric
from app.services.alert_evaluator import evaluate_rules
from app.services.scheduler import ALERT_JOB_ID, register_alert_job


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


def _make_rule(db, **overrides):
    data = {
        "name": "CPU 高",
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
    rule = AlertRule(**data)
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


def _add_metric(db, host, value, collected_at, metric="cpu_percent"):
    db.add(
        Metric(
            host_id=host.id,
            metric=metric,
            value=value,
            collected_at=collected_at,
        )
    )
    db.commit()


def _events(db):
    return list(db.scalars(select(AlertEvent).order_by(AlertEvent.id)))


def test_requires_consecutive_breaches(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, duration=2)

    _add_metric(db, host, 90, base - timedelta(minutes=1))
    result = evaluate_rules(db, now=base)
    assert result.fired == 0
    assert _events(db) == []

    _add_metric(db, host, 95, base)
    result = evaluate_rules(db, now=base + timedelta(seconds=10))
    assert result.fired == 1
    events = _events(db)
    assert len(events) == 1
    assert events[0].status == "pending"
    assert events[0].value == 95


def test_deduplicates_within_silence(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, silence_minutes=5)

    _add_metric(db, host, 90, base - timedelta(minutes=1))
    _add_metric(db, host, 95, base)
    evaluate_rules(db, now=base)
    assert len(_events(db)) == 1

    _add_metric(db, host, 97, base + timedelta(seconds=30))
    result = evaluate_rules(db, now=base + timedelta(minutes=1))
    assert result.fired == 0
    assert result.skipped == 1
    assert len(_events(db)) == 1


def test_recovery_resolves_event(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db)

    _add_metric(db, host, 90, base - timedelta(minutes=1))
    _add_metric(db, host, 95, base)
    evaluate_rules(db, now=base)

    _add_metric(db, host, 50, base + timedelta(minutes=1))
    result = evaluate_rules(db, now=base + timedelta(minutes=1))
    assert result.resolved == 1
    events = _events(db)
    assert len(events) == 1
    assert events[0].status == "resolved"


def test_refire_after_silence(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, silence_minutes=5)

    _add_metric(db, host, 90, base - timedelta(minutes=1))
    _add_metric(db, host, 95, base)
    evaluate_rules(db, now=base)

    event = _events(db)[0]
    event.status = "resolved"
    event.triggered_at = base - timedelta(minutes=6)
    db.commit()

    _add_metric(db, host, 99, base)
    result = evaluate_rules(db, now=base)
    assert result.fired == 1
    assert len(_events(db)) == 2


def test_less_than_operator(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, operator="<", threshold=20, duration=1)

    _add_metric(db, host, 10, base)
    result = evaluate_rules(db, now=base)
    assert result.fired == 1
    assert _events(db)[0].value == 10


def test_disabled_rule_is_ignored(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, enabled=False, duration=1)

    _add_metric(db, host, 99, base)
    result = evaluate_rules(db, now=base)
    assert result.enabled_rules == 0
    assert result.fired == 0
    assert _events(db) == []


def test_no_samples_does_not_resolve_active_event(db):
    base = datetime(2026, 1, 1, 12, 0, 0)
    host = _make_host(db)
    _make_rule(db, duration=2)

    _add_metric(db, host, 90, base - timedelta(minutes=1))
    _add_metric(db, host, 95, base)
    evaluate_rules(db, now=base)
    assert _events(db)[0].status == "pending"

    db.execute(delete(Metric))
    db.commit()

    result = evaluate_rules(db, now=base + timedelta(minutes=2))
    assert result.resolved == 0
    assert _events(db)[0].status == "pending"


def test_scheduler_registers_alert_job():
    sched = BackgroundScheduler(timezone=ZoneInfo("Asia/Shanghai"))
    sched.start()
    try:
        register_alert_job(sched)
        job = sched.get_job(ALERT_JOB_ID)
        assert job is not None
        assert job.name == "alert-evaluator"
    finally:
        sched.shutdown(wait=False)

