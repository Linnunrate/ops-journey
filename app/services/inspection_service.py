from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.metrics import (
    ABNORMAL_THRESHOLDS,
    METRIC_KEYS,
    METRIC_LABELS,
    METRIC_META,
    METRIC_UNITS,
)
from app.core.schedule import TIMEZONE
from app.db.session import SessionLocal
from app.models.host import Host
from app.models.host_group import HostGroup
from app.models.inspection import InspectionReport, InspectionTask
from app.schemas.inspection import (
    InspectionTaskCreate,
    InspectionTaskUpdate,
    InspectionReportOut,
)
from app.services.collect_service import collect_hosts

ROOT_DIR = Path(__file__).resolve().parents[2]
REPORT_DIR = ROOT_DIR / "reports"
TEMPLATE_DIR = ROOT_DIR / "app" / "templates"


class InspectionError(ValueError):
    """Domain error surfaced as a 4xx response by API and web layers."""


def _now() -> datetime:
    return datetime.now(TIMEZONE).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def _validate_target(db: Session, target_type: str, target_id: int | None) -> None:
    if target_type == "all":
        return
    if target_type == "group":
        if target_id is None or db.get(HostGroup, target_id) is None:
            raise InspectionError("目标分组不存在")
        return
    if target_type == "host":
        if target_id is None or db.get(Host, target_id) is None:
            raise InspectionError("目标主机不存在")
        return
    raise InspectionError("不支持的目标类型")


def list_tasks(db: Session) -> list[InspectionTask]:
    return list(db.scalars(select(InspectionTask).order_by(InspectionTask.id.desc())))


def get_task(db: Session, task_id: int) -> InspectionTask | None:
    return db.get(InspectionTask, task_id)


def create_task(db: Session, payload: InspectionTaskCreate) -> InspectionTask:
    _validate_target(db, payload.target_type, payload.target_id)
    task = InspectionTask(
        name=payload.name,
        target_type=payload.target_type,
        target_id=None if payload.target_type == "all" else payload.target_id,
        metrics=payload.metrics,
        schedule=payload.schedule,
        enabled=payload.enabled,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def update_task(
    db: Session,
    task: InspectionTask,
    payload: InspectionTaskUpdate,
) -> InspectionTask:
    data = payload.model_dump(exclude_unset=True)
    if data.get("name") is not None:
        task.name = data["name"]
    if data.get("schedule") is not None:
        task.schedule = data["schedule"]
    if data.get("enabled") is not None:
        task.enabled = data["enabled"]
    if "metrics" in data:
        task.metrics = data["metrics"]

    target_type = data.get("target_type", task.target_type)
    target_id = data.get("target_id", task.target_id)
    if target_type == "all":
        target_id = None
    if "target_type" in data or "target_id" in data:
        _validate_target(db, target_type, target_id)
        task.target_type = target_type
        task.target_id = target_id

    db.commit()
    db.refresh(task)
    return task


def delete_task(db: Session, task: InspectionTask) -> None:
    reports = list(
        db.scalars(select(InspectionReport).where(InspectionReport.task_id == task.id))
    )
    for report in reports:
        path = report_file(report)
        if path is not None:
            path.unlink(missing_ok=True)
    db.delete(task)
    db.commit()


def _resolve_hosts(db: Session, task: InspectionTask) -> list[Host]:
    stmt = select(Host).order_by(Host.id)
    if task.target_type == "group":
        stmt = stmt.where(Host.group_id == task.target_id)
    elif task.target_type == "host":
        stmt = stmt.where(Host.id == task.target_id)
    elif task.target_type != "all":
        return []
    return list(db.scalars(stmt))


def _selected_metrics(task: InspectionTask | None) -> list[str]:
    if task is not None and task.metrics:
        chosen = set(task.metrics)
        return [key for key in METRIC_KEYS if key in chosen]
    return list(METRIC_KEYS)


def _host_summary(result: Any, selected: list[str]) -> dict[str, Any]:
    metrics = {
        key: float(result.metrics[key])
        for key in selected
        if key in result.metrics
    }
    abnormal_metrics = [
        {
            "key": key,
            "label": METRIC_LABELS.get(key, key),
            "value": value,
            "unit": METRIC_UNITS.get(key, ""),
        }
        for key, value in metrics.items()
        if key in ABNORMAL_THRESHOLDS and value >= ABNORMAL_THRESHOLDS[key]
    ]
    reasons: list[str] = []
    if not result.success:
        reasons.append(result.error or "采集失败")
    reasons.extend(
        f"{item['label']} {item['value']:.2f}{item['unit']}" for item in abnormal_metrics
    )
    return {
        "host_id": result.host_id,
        "hostname": result.hostname,
        "ip": result.ip,
        "status": result.status,
        "success": result.success,
        "error": result.error,
        "collected_at": _iso(result.collected_at),
        "metrics": metrics,
        "abnormal_keys": [item["key"] for item in abnormal_metrics],
        "abnormal_metrics": abnormal_metrics,
        "abnormal": (not result.success) or bool(abnormal_metrics),
        "reasons": reasons,
    }


def _build_summary(
    task: InspectionTask,
    batch: Any,
    *,
    trigger: str,
    retry_of: int | None,
    started: datetime,
    finished: datetime,
) -> dict[str, Any]:
    selected = _selected_metrics(task)
    hosts = [_host_summary(item, selected) for item in batch.results]
    total = len(hosts)
    failed = sum(1 for item in hosts if not item["success"])
    abnormal_hosts = [
        {
            "hostname": item["hostname"],
            "ip": item["ip"],
            "reasons": item["reasons"],
        }
        for item in hosts
        if item["abnormal"]
    ]
    target_label = {
        "all": "全部主机",
        "group": f"分组 #{task.target_id}",
        "host": f"主机 #{task.target_id}",
    }.get(task.target_type, task.target_type)
    return {
        "task_id": task.id,
        "task_name": task.name,
        "target_type": task.target_type,
        "target_id": task.target_id,
        "target_label": target_label,
        "trigger": trigger,
        "retry_of": retry_of,
        "metrics": selected,
        "total": total,
        "success": total - failed,
        "failed": failed,
        "online": sum(1 for item in hosts if item["status"] == "online"),
        "abnormal": sum(1 for item in hosts if item["abnormal"]),
        "abnormal_hosts": abnormal_hosts,
        "hosts": hosts,
        "started_at": _iso(started),
        "finished_at": _iso(finished),
        "generated_at": _iso(finished),
        "duration_ms": int(batch.duration_ms),
    }


def _report_environment() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_report_html(summary: dict[str, Any]) -> str:
    metric_columns = [item for item in METRIC_META if item[0] in summary["metrics"]]
    template = _report_environment().get_template("inspection_report.html")
    return template.render(report=summary, metric_columns=metric_columns)


def create_report(
    db: Session,
    task: InspectionTask,
    *,
    trigger: str = "manual",
    retry_of: int | None = None,
) -> InspectionReport:
    report = InspectionReport(
        task_id=task.id,
        status="pending",
        summary={
            "task_name": task.name,
            "trigger": trigger,
            "retry_of": retry_of,
        },
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


def run_report(report_id: int) -> InspectionReport | None:
    db = SessionLocal()
    started = _now()
    try:
        report = db.get(InspectionReport, report_id)
        if report is None:
            return None
        if report.status in ("success", "failed", "running"):
            return report
        meta = dict(report.summary or {})
        trigger = str(meta.get("trigger") or "manual")
        retry_of = meta.get("retry_of")
        task = db.get(InspectionTask, report.task_id)

        report.status = "running"
        report.started_at = started
        db.commit()

        try:
            if task is None:
                raise InspectionError("巡检任务不存在")
            hosts = _resolve_hosts(db, task)
            if not hosts:
                raise InspectionError("目标范围内没有主机")
            batch = collect_hosts(db, hosts, purge=True)
            finished = _now()
            summary = _build_summary(
                task,
                batch,
                trigger=trigger,
                retry_of=retry_of,
                started=started,
                finished=finished,
            )
            summary["report_id"] = report.id
            html = render_report_html(summary)
            REPORT_DIR.mkdir(parents=True, exist_ok=True)
            filename = f"inspection_{report.id}.html"
            (REPORT_DIR / filename).write_text(html, encoding="utf-8")
            report.html_path = f"reports/{filename}"
            report.summary = summary
            # All hosts failing still produces a readable report, but the
            # report is marked failed so it can be retried from the UI/API.
            report.status = "success" if batch.success > 0 else "failed"
            report.finished_at = finished
        except Exception as exc:
            db.rollback()
            report = db.get(InspectionReport, report_id)
            if report is None:
                return None
            task = db.get(InspectionTask, report.task_id)
            finished = _now()
            report.status = "failed"
            report.finished_at = finished
            report.summary = {
                "report_id": report.id,
                "task_id": report.task_id,
                "task_name": task.name if task is not None else meta.get("task_name"),
                "trigger": trigger,
                "retry_of": retry_of,
                "error": str(exc),
                "metrics": _selected_metrics(task),
                "total": 0,
                "success": 0,
                "failed": 0,
                "online": 0,
                "abnormal": 0,
                "abnormal_hosts": [],
                "hosts": [],
                "started_at": _iso(started),
                "finished_at": _iso(finished),
                "generated_at": _iso(finished),
                "duration_ms": 0,
            }
        db.commit()
        db.refresh(report)
        return report
    finally:
        db.close()


def report_file(report: InspectionReport) -> Path | None:
    if not report.html_path:
        return None
    try:
        path = (ROOT_DIR / report.html_path).resolve()
        path.relative_to(REPORT_DIR.resolve())
    except (ValueError, OSError):
        return None
    return path if path.is_file() else None


def report_out(
    report: InspectionReport,
    *,
    task_name: str | None = None,
) -> InspectionReportOut:
    summary = report.summary or {}
    resolved_name = task_name or summary.get("task_name") or f"任务 #{report.task_id}"
    path = report_file(report)
    return InspectionReportOut(
        id=report.id,
        task_id=report.task_id,
        task_name=str(resolved_name),
        status=report.status,
        trigger=str(summary.get("trigger") or "manual"),
        retry_of=summary.get("retry_of"),
        summary=summary,
        html_path=report.html_path,
        started_at=report.started_at,
        finished_at=report.finished_at,
        created_at=report.created_at,
        download_url=(
            f"/api/v1/inspection/reports/{report.id}/download"
            if path is not None
            else None
        ),
    )


def list_reports(
    db: Session,
    *,
    task_id: int | None = None,
    limit: int = 50,
) -> list[InspectionReport]:
    stmt = select(InspectionReport).order_by(
        InspectionReport.created_at.desc(),
        InspectionReport.id.desc(),
    )
    if task_id is not None:
        stmt = stmt.where(InspectionReport.task_id == task_id)
    return list(db.scalars(stmt.limit(limit)))


def retry_report(db: Session, report_id: int) -> InspectionReport:
    report = db.get(InspectionReport, report_id)
    if report is None:
        raise InspectionError("巡检报告不存在")
    if report.status != "failed":
        raise InspectionError("只有失败的巡检报告可以重试")
    task = db.get(InspectionTask, report.task_id)
    if task is None:
        raise InspectionError("巡检任务不存在")
    return create_report(db, task, trigger="retry", retry_of=report.id)
