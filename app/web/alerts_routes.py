from datetime import datetime

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.metrics import METRIC_LABELS, METRIC_META
from app.db.session import get_db
from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host
from app.models.user import User
from app.schemas.alert import AlertRuleCreate, AlertRuleUpdate
from app.services.alert_service import (
    create_rule,
    delete_rule,
    list_rules,
    update_rule,
)
from app.web.routes import (
    _can_write,
    _current_user,
    _error,
    _redirect_to_login,
    _validation_message,
    templates,
)

router = APIRouter(include_in_schema=False)

ALERT_MESSAGES = {
    "created": "告警规则已创建。",
    "updated": "告警规则已更新。",
    "deleted": "告警规则已删除。",
    "enabled": "告警规则已启用。",
    "disabled": "告警规则已停用。",
    "acked": "告警已确认。",
    "resolved": "告警已恢复，无需确认。",
}
OPERATORS = [">=", ">", "<=", "<"]
SEVERITIES = ["P1", "P2", "P3"]
CHANNELS = [("dingtalk", "钉钉"), ("wecom", "企微")]
EVENT_STATUSES = ["pending", "acknowledged", "resolved"]


def _alert_values(rule: AlertRule | None = None) -> dict:
    if rule is None:
        return {
            "name": "",
            "metric": "cpu_percent",
            "operator": ">=",
            "threshold": "80",
            "duration": "1",
            "severity": "P2",
            "silence_minutes": "5",
            "channels": ["dingtalk"],
            "enabled": True,
        }
    return {
        "name": rule.name,
        "metric": rule.metric,
        "operator": rule.operator,
        "threshold": f"{rule.threshold:g}",
        "duration": str(rule.duration),
        "severity": rule.severity,
        "silence_minutes": str(rule.silence_minutes),
        "channels": list(rule.channels or ["dingtalk"]),
        "enabled": rule.enabled,
    }


def _alert_error_message(exc: Exception) -> str:
    text = _validation_message(exc)
    replacements = {
        "Input should be a valid number, unable to parse string as a number": "必须是数字",
        "Input should be a valid integer, unable to parse string as an integer": "必须是整数",
        "Input should be greater than or equal to 0": "不能小于 0",
        "Input should be greater than or equal to 1": "不能小于 1",
        "Input should be less than or equal to 60": "不能超过 60",
        "Input should be less than or equal to 1440": "不能超过 1440",
    }
    for source, target in replacements.items():
        text = text.replace(source, target)
    return text


def _alert_form(
    request: Request,
    user: User,
    *,
    heading: str,
    action: str,
    values: dict,
    error: str | None = None,
):
    return templates.TemplateResponse(
        request,
        "alert_form.html",
        {
            "user": user,
            "active": "alerts",
            "heading": heading,
            "action": action,
            "values": values,
            "metric_meta": METRIC_META,
            "operators": OPERATORS,
            "severities": SEVERITIES,
            "channels": CHANNELS,
            "error": error,
        },
    )


def _get_rule_or_error(
    request: Request,
    user: User,
    db: Session,
    rule_id: int,
):
    rule = db.get(AlertRule, rule_id)
    if rule is None:
        return None, _error(request, user, 404, "告警规则不存在", active="alerts")
    return rule, None


def _form_values_from_request(
    *,
    name: str,
    metric: str,
    operator: str,
    threshold: str,
    duration: str,
    severity: str,
    silence_minutes: str,
    channels: list[str] | None,
    enabled: str,
) -> dict:
    return {
        "name": name,
        "metric": metric,
        "operator": operator,
        "threshold": threshold,
        "duration": duration,
        "severity": severity,
        "silence_minutes": silence_minutes,
        "channels": channels or ["dingtalk"],
        "enabled": enabled == "1",
    }


def _build_rule_payload(values: dict, *, update: bool):
    cls = AlertRuleUpdate if update else AlertRuleCreate
    return cls(
        name=values["name"],
        metric=values["metric"],
        operator=values["operator"],
        threshold=values["threshold"],
        duration=values["duration"],
        severity=values["severity"],
        silence_minutes=values["silence_minutes"],
        channels=values["channels"],
        enabled=values["enabled"],
    )


@router.get("/alerts", response_class=HTMLResponse)
def alerts_page(
    request: Request,
    status: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    rule_id: int | None = Query(default=None, ge=1),
    msg: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()

    rules, _total_rules = list_rules(db, page=1, page_size=100)
    stmt = select(AlertEvent).join(AlertRule, AlertRule.id == AlertEvent.rule_id)
    if status in EVENT_STATUSES:
        stmt = stmt.where(AlertEvent.status == status)
    if severity in SEVERITIES:
        stmt = stmt.where(AlertRule.severity == severity)
    if rule_id is not None:
        stmt = stmt.where(AlertEvent.rule_id == rule_id)

    events = list(
        db.scalars(
            stmt.order_by(AlertEvent.triggered_at.desc(), AlertEvent.id.desc()).limit(100)
        )
    )
    rows = []
    for event in events:
        rows.append(
            {
                "event": event,
                "rule": db.get(AlertRule, event.rule_id),
                "host": db.get(Host, event.host_id),
                "acker": (
                    db.get(User, event.acknowledged_by)
                    if event.acknowledged_by is not None
                    else None
                ),
            }
        )

    counts = {
        status_name: db.scalar(
            select(func.count())
            .select_from(AlertEvent)
            .where(AlertEvent.status == status_name)
        )
        or 0
        for status_name in EVENT_STATUSES
    }
    notification_configured = bool(
        (settings.dingtalk_webhook or "").strip()
        or (settings.wecom_webhook or "").strip()
    )
    return templates.TemplateResponse(
        request,
        "alerts.html",
        {
            "user": user,
            "active": "alerts",
            "can_write": _can_write(user),
            "can_admin": user.role == "admin",
            "rows": rows,
            "rules": rules,
            "counts": counts,
            "metric_labels": METRIC_LABELS,
            "selected_status": status if status in EVENT_STATUSES else "",
            "selected_severity": severity if severity in SEVERITIES else "",
            "selected_rule": rule_id,
            "message": ALERT_MESSAGES.get(msg or ""),
            "notification_configured": notification_configured,
        },
    )


@router.get("/alerts/rules/new", response_class=HTMLResponse)
def new_alert_rule_page(request: Request, db: Session = Depends(get_db)):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新建告警规则", active="alerts")
    return _alert_form(
        request,
        user,
        heading="新建告警规则",
        action="/alerts/rules/new",
        values=_alert_values(),
    )


@router.post("/alerts/rules/new")
def new_alert_rule_submit(
    request: Request,
    name: str = Form(""),
    metric: str = Form("cpu_percent"),
    operator: str = Form(">="),
    threshold: str = Form("80"),
    duration: str = Form("1"),
    severity: str = Form("P2"),
    silence_minutes: str = Form("5"),
    channels: list[str] | None = Form(default=None),
    enabled: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能新建告警规则", active="alerts")

    values = _form_values_from_request(
        name=name,
        metric=metric,
        operator=operator,
        threshold=threshold,
        duration=duration,
        severity=severity,
        silence_minutes=silence_minutes,
        channels=channels,
        enabled=enabled,
    )
    try:
        payload = _build_rule_payload(values, update=False)
        create_rule(db, payload)
    except (ValidationError, ValueError) as exc:
        return _alert_form(
            request,
            user,
            heading="新建告警规则",
            action="/alerts/rules/new",
            values=values,
            error=_alert_error_message(exc),
        )
    return RedirectResponse("/alerts?msg=created", status_code=303)


@router.get("/alerts/rules/{rule_id}/edit", response_class=HTMLResponse)
def edit_alert_rule_page(
    request: Request,
    rule_id: int,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑告警规则", active="alerts")
    rule, error_response = _get_rule_or_error(request, user, db, rule_id)
    if error_response is not None:
        return error_response
    return _alert_form(
        request,
        user,
        heading=f"编辑告警规则：{rule.name}",
        action=f"/alerts/rules/{rule.id}/edit",
        values=_alert_values(rule),
    )


@router.post("/alerts/rules/{rule_id}/edit")
def edit_alert_rule_submit(
    request: Request,
    rule_id: int,
    name: str = Form(""),
    metric: str = Form("cpu_percent"),
    operator: str = Form(">="),
    threshold: str = Form("80"),
    duration: str = Form("1"),
    severity: str = Form("P2"),
    silence_minutes: str = Form("5"),
    channels: list[str] | None = Form(default=None),
    enabled: str = Form(""),
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能编辑告警规则", active="alerts")
    rule, error_response = _get_rule_or_error(request, user, db, rule_id)
    if error_response is not None:
        return error_response

    values = _form_values_from_request(
        name=name,
        metric=metric,
        operator=operator,
        threshold=threshold,
        duration=duration,
        severity=severity,
        silence_minutes=silence_minutes,
        channels=channels,
        enabled=enabled,
    )
    try:
        payload = _build_rule_payload(values, update=True)
        update_rule(db, rule, payload)
    except (ValidationError, ValueError) as exc:
        return _alert_form(
            request,
            user,
            heading=f"编辑告警规则：{rule.name}",
            action=f"/alerts/rules/{rule.id}/edit",
            values=values,
            error=_alert_error_message(exc),
        )
    return RedirectResponse("/alerts?msg=updated", status_code=303)


@router.post("/alerts/rules/{rule_id}/toggle")
def toggle_alert_rule(
    request: Request,
    rule_id: int,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能启停告警规则", active="alerts")
    rule, error_response = _get_rule_or_error(request, user, db, rule_id)
    if error_response is not None:
        return error_response
    rule.enabled = not rule.enabled
    db.commit()
    msg = "enabled" if rule.enabled else "disabled"
    return RedirectResponse(f"/alerts?msg={msg}", status_code=303)


@router.post("/alerts/rules/{rule_id}/delete")
def delete_alert_rule_submit(
    request: Request,
    rule_id: int,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能删除告警规则", active="alerts")
    rule, error_response = _get_rule_or_error(request, user, db, rule_id)
    if error_response is not None:
        return error_response
    delete_rule(db, rule)
    return RedirectResponse("/alerts?msg=deleted", status_code=303)


@router.post("/alerts/events/{event_id}/ack")
def ack_alert_event(
    request: Request,
    event_id: int,
    db: Session = Depends(get_db),
):
    user = _current_user(request, db)
    if user is None:
        return _redirect_to_login()
    if not _can_write(user):
        return _error(request, user, 403, "当前角色只读，不能确认告警", active="alerts")
    event = db.get(AlertEvent, event_id)
    if event is None:
        return _error(request, user, 404, "告警事件不存在", active="alerts")
    if event.status == "resolved":
        return RedirectResponse("/alerts?msg=resolved", status_code=303)
    if event.status == "pending":
        event.status = "acknowledged"
        event.acknowledged_by = user.id
        event.acknowledged_at = datetime.now()
        db.commit()
    return RedirectResponse("/alerts?msg=acked", status_code=303)
