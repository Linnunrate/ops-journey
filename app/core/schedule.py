"""Cron schedule helpers shared by API validation and APScheduler."""

from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

TIMEZONE = ZoneInfo("Asia/Shanghai")


def validate_schedule(expression: str) -> str:
    """Validate a five-field crontab expression and return it normalized."""
    normalized = " ".join((expression or "").split())
    if len(normalized.split()) != 5:
        raise ValueError("cron 表达式必须是 5 段：分 时 日 月 周")
    try:
        CronTrigger.from_crontab(normalized, timezone=TIMEZONE)
    except Exception:
        raise ValueError("cron 表达式不合法，示例：*/5 * * * *") from None
    return normalized


def make_trigger(expression: str) -> CronTrigger:
    return CronTrigger.from_crontab(
        validate_schedule(expression),
        timezone=TIMEZONE,
    )
