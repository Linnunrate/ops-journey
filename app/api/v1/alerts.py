from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.user import User
from app.schemas.alert import (
    AlertRuleCreate,
    AlertRuleList,
    AlertRuleOut,
    AlertRuleUpdate,
)
from app.schemas.alert_event import AlertEventList, AlertEventOut
from app.services.alert_service import (
    create_rule,
    delete_rule,
    list_rules,
    update_rule,
)

rule_router = APIRouter(prefix="/alert-rules", tags=["alerts"])
event_router = APIRouter(prefix="/alerts", tags=["alerts"])


def _get_rule_or_404(db: Session, rule_id: int) -> AlertRule:
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert rule not found",
        )
    return rule


def _get_event_or_404(db: Session, event_id: int) -> AlertEvent:
    event = db.get(AlertEvent, event_id)
    if event is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert event not found",
        )
    return event


def _event_out(db: Session, event: AlertEvent) -> AlertEventOut:
    rule = db.get(AlertRule, event.rule_id)
    host = db.get(Host, event.host_id)
    acker = db.get(User, event.acknowledged_by) if event.acknowledged_by else None
    return AlertEventOut(
        id=event.id,
        rule_id=event.rule_id,
        rule_name=rule.name if rule else "",
        severity=rule.severity if rule else "",
        host_id=event.host_id,
        hostname=host.hostname if host else "",
        ip=host.ip if host else "",
        metric=event.metric,
        value=event.value,
        status=event.status,
        triggered_at=event.triggered_at,
        acknowledged_by=event.acknowledged_by,
        acknowledged_by_name=acker.username if acker else None,
        acknowledged_at=event.acknowledged_at,
    )


@rule_router.get("", response_model=AlertRuleList, summary="List alert rules")
def list_alert_rules(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    keyword: str | None = Query(default=None, max_length=128),
    enabled: bool | None = Query(default=None),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertRuleList:
    items, total = list_rules(
        db,
        page=page,
        page_size=page_size,
        keyword=keyword,
        enabled=enabled,
    )
    return AlertRuleList(items=items, total=total, page=page, page_size=page_size)


@rule_router.post(
    "",
    response_model=AlertRuleOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create alert rule",
)
def create_alert_rule(
    payload: AlertRuleCreate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AlertRule:
    return create_rule(db, payload)


@rule_router.get("/{rule_id}", response_model=AlertRuleOut, summary="Get alert rule")
def get_alert_rule(
    rule_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertRule:
    return _get_rule_or_404(db, rule_id)


@rule_router.patch("/{rule_id}", response_model=AlertRuleOut, summary="Update alert rule")
def update_alert_rule(
    rule_id: int,
    payload: AlertRuleUpdate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AlertRule:
    rule = _get_rule_or_404(db, rule_id)
    try:
        return update_rule(db, rule, payload)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None


@rule_router.delete(
    "/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete alert rule",
)
def delete_alert_rule(
    rule_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Response:
    rule = _get_rule_or_404(db, rule_id)
    delete_rule(db, rule)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@event_router.get("", response_model=AlertEventList, summary="List alert events")
def list_alert_events(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status_filter: Literal["pending", "acknowledged", "resolved"] | None = Query(
        default=None, alias="status"
    ),
    severity_filter: Literal["P1", "P2", "P3"] | None = Query(
        default=None, alias="severity"
    ),
    host_id: int | None = Query(default=None, ge=1),
    rule_id: int | None = Query(default=None, ge=1),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertEventList:
    conditions = []
    if status_filter:
        conditions.append(AlertEvent.status == status_filter)
    if severity_filter:
        conditions.append(AlertRule.severity == severity_filter)
    if host_id:
        conditions.append(AlertEvent.host_id == host_id)
    if rule_id:
        conditions.append(AlertEvent.rule_id == rule_id)

    base = select(AlertEvent).join(
        AlertRule, AlertRule.id == AlertEvent.rule_id
    ).join(Host, Host.id == AlertEvent.host_id)
    count_stmt = (
        select(func.count())
        .select_from(AlertEvent)
        .join(AlertRule, AlertRule.id == AlertEvent.rule_id)
        .join(Host, Host.id == AlertEvent.host_id)
    )
    if conditions:
        base = base.where(*conditions)
        count_stmt = count_stmt.where(*conditions)

    total = int(db.scalar(count_stmt) or 0)
    events = list(
        db.scalars(
            base.order_by(AlertEvent.triggered_at.desc(), AlertEvent.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    items = [_event_out(db, event) for event in events]
    return AlertEventList(total=total, page=page, page_size=page_size, items=items)


@event_router.get("/{event_id}", response_model=AlertEventOut, summary="Get alert event")
def get_alert_event(
    event_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AlertEventOut:
    return _event_out(db, _get_event_or_404(db, event_id))


@event_router.post(
    "/{event_id}/ack",
    response_model=AlertEventOut,
    summary="Acknowledge alert event",
)
def ack_alert_event(
    event_id: int,
    user: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> AlertEventOut:
    event = _get_event_or_404(db, event_id)
    if event.status == "resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Resolved alert cannot be acknowledged",
        )
    if event.status == "pending":
        event.status = "acknowledged"
        event.acknowledged_by = user.id
        event.acknowledged_at = datetime.now()
        db.commit()
        db.refresh(event)
    return _event_out(db, event)


