"""DingTalk / WeCom webhook notifications for alert events."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.config import settings
from app.models.alert import AlertEvent, AlertRule
from app.models.host import Host

CHANNEL_LABELS = {
    "dingtalk": "钉钉",
    "wecom": "企业微信",
}


@dataclass
class NotificationResult:
    channel: str
    ok: bool
    skipped: bool = False
    status_code: int | None = None
    error: str | None = None


def _webhook_url(channel: str) -> str:
    if channel == "dingtalk":
        return settings.dingtalk_webhook.strip()
    if channel == "wecom":
        return settings.wecom_webhook.strip()
    return ""


def _payload(channel: str, title: str, text: str) -> dict:
    if channel == "wecom":
        return {"msgtype": "markdown", "markdown": {"content": text}}
    return {"msgtype": "markdown", "markdown": {"title": title, "text": text}}


def send_webhook(
    channel: str,
    title: str,
    text: str,
    *,
    url: str | None = None,
    timeout: float | None = None,
) -> NotificationResult:
    channel = (channel or "").lower()
    if channel not in CHANNEL_LABELS:
        return NotificationResult(
            channel=channel,
            ok=False,
            error=f"unsupported channel: {channel}",
        )

    target = (url or _webhook_url(channel)).strip()
    if not target:
        return NotificationResult(channel=channel, ok=False, skipped=True)

    try:
        response = httpx.post(
            target,
            json=_payload(channel, title, text),
            timeout=settings.webhook_timeout_seconds if timeout is None else timeout,
        )
    except httpx.HTTPError as exc:
        return NotificationResult(channel=channel, ok=False, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - notification must never break alerts
        return NotificationResult(channel=channel, ok=False, error=str(exc))

    ok = 200 <= response.status_code < 300
    return NotificationResult(
        channel=channel,
        ok=ok,
        status_code=response.status_code,
        error=None if ok else f"HTTP {response.status_code}",
    )


def _alert_text(
    event: AlertEvent,
    rule: AlertRule,
    host: Host,
    *,
    recovered: bool = False,
) -> str:
    action = "已恢复" if recovered else "触发"
    return "\n".join(
        [
            f"### {rule.severity} 告警{action}：{rule.name}",
            f"- 主机：{host.hostname}（{host.ip}）",
            f"- 指标：{rule.metric} {rule.operator} {rule.threshold}",
            f"- 当前值：{event.value}",
            f"- 事件 ID：#{event.id}",
            f"- 时间：{event.triggered_at:%Y-%m-%d %H:%M:%S}",
        ]
    )


def notify_alert_event(
    event: AlertEvent,
    rule: AlertRule,
    host: Host,
) -> list[NotificationResult]:
    title = f"[{rule.severity}] {rule.name} · {host.hostname}"
    text = _alert_text(event, rule, host)
    return [
        send_webhook(channel, title, text)
        for channel in (rule.channels or [])
    ]


def notify_recovery_event(
    event: AlertEvent,
    rule: AlertRule,
    host: Host,
) -> list[NotificationResult]:
    title = f"[恢复] {rule.name} · {host.hostname}"
    text = _alert_text(event, rule, host, recovered=True)
    return [
        send_webhook(channel, title, text)
        for channel in (rule.channels or [])
    ]
