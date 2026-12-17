"""Evaluate enabled alert rules against the latest metric samples."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.metric import Metric
from app.services.notification_service import (
    notify_alert_event,
    notify_recovery_event,
)

ACTIVE_STATUSES = ("pending", "acknowledged")
COMPARATORS = {
    ">=": operator.ge,
    ">": operator.gt,
    "<=": operator.le,
    "<": operator.lt,
}


@dataclass
class AlertEvaluationResult:
    enabled_rules: int = 0
    evaluated: int = 0
    fired: int = 0
    resolved: int = 0
    skipped: int = 0


def _latest_event(db: Session, rule_id: int, host_id: int) -> AlertEvent | None:
    return db.scalar(
        select(AlertEvent)
        .where(
            AlertEvent.rule_id == rule_id,
            AlertEvent.host_id == host_id,
        )
        .order_by(AlertEvent.triggered_at.desc(), AlertEvent.id.desc())
        .limit(1)
    )


def evaluate_rules(
    db: Session,
    *,
    now: datetime | None = None,
    commit: bool = True,
    notify: bool = True,
) -> AlertEvaluationResult:
    """Evaluate all enabled rules against each host's latest N samples."""
    now = now or datetime.now()
    rules = list(
        db.scalars(
            select(AlertRule)
            .where(AlertRule.enabled.is_(True))
            .order_by(AlertRule.id)
        )
    )
    hosts = list(db.scalars(select(Host).order_by(Host.id)))
    result = AlertEvaluationResult(enabled_rules=len(rules))
    fired_events: list[tuple[AlertEvent, AlertRule, Host]] = []
    resolved_events: list[tuple[AlertEvent, AlertRule, Host]] = []

    for rule in rules:
        comparator = COMPARATORS.get(rule.operator)
        if comparator is None:
            continue

        required = max(int(rule.duration or 1), 1)
        for host in hosts:
            result.evaluated += 1

            samples = list(
                db.scalars(
                    select(Metric)
                    .where(
                        Metric.host_id == host.id,
                        Metric.metric == rule.metric,
                    )
                    .order_by(Metric.collected_at.desc(), Metric.id.desc())
                    .limit(required)
                )
            )
            if len(samples) < required:
                continue

            last_event = _latest_event(db, rule.id, host.id)
            breach = all(
                comparator(sample.value, rule.threshold) for sample in samples
            )

            if breach:
                if last_event is not None and last_event.triggered_at is not None:
                    elapsed = now - last_event.triggered_at
                    if elapsed < timedelta(minutes=rule.silence_minutes):
                        result.skipped += 1
                        continue

                event = AlertEvent(
                    rule_id=rule.id,
                    host_id=host.id,
                    metric=rule.metric,
                    value=samples[0].value,
                    status="pending",
                    triggered_at=now,
                )
                db.add(event)
                fired_events.append((event, rule, host))
                result.fired += 1
            else:
                if last_event is not None and last_event.status in ACTIVE_STATUSES:
                    last_event.status = "resolved"
                    resolved_events.append((last_event, rule, host))
                    result.resolved += 1

    if commit:
        db.commit()
        if notify:
            for event, rule, host in fired_events:
                try:
                    notify_alert_event(event, rule, host)
                except Exception:
                    # 通知失败不影响告警事件落库。
                    continue
            for event, rule, host in resolved_events:
                try:
                    notify_recovery_event(event, rule, host)
                except Exception:
                    continue
    return result
