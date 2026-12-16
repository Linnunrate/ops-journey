from datetime import datetime
from pathlib import Path

import pytest
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from app.core.metrics import METRIC_KEYS
from app.core.schedule import TIMEZONE, make_trigger, validate_schedule
from app.models.host import Host
from app.models.host_group import HostGroup
from app.models.inspection import InspectionReport, InspectionTask
from app.schemas.collect import BatchCollectResult, HostCollectResult
from app.services import inspection_service
from app.services.scheduler import JOB_PREFIX, sync_jobs

ADMIN = ("admin", "admin123456")
OPERATOR = ("operator", "operator12345")
VIEWER = ("viewer", "viewer12345")

ALL_METRICS = {
    "cpu_percent": 12.5,
    "mem_percent": 40.0,
    "disk_percent": 55.0,
    "load1": 0.2,
    "net_rx_bps": 100.0,
    "net_tx_bps": 50.0,
}


def _login_ui(client, who=ADMIN):
    username, password = who
    response = client.post(
        "/login",
        data={"username": username, "password": password},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/assets"
    return response


def _fake_batch(hosts, *, success=True, metrics=None, error="timeout"):
    results = [
        HostCollectResult(
            host_id=host.id,
            hostname=host.hostname,
            ip=host.ip,
            success=success,
            status="online" if success else "failed",
            error=None if success else error,
            metrics=(metrics if metrics is not None else ALL_METRICS) if success else {},
            collected_at=datetime.now(),
        )
        for host in hosts
    ]
    return BatchCollectResult(
        total=len(results),
        success=len(results) if success else 0,
        failed=0 if success else len(results),
        duration_ms=42,
        purged=0,
        results=results,
    )


def _create_host(db, hostname="local-01", ip="127.0.0.1", group_id=None):
    host = Host(
        hostname=hostname,
        ip=ip,
        username="devops",
        auth_type="key",
        group_id=group_id,
        status="online",
    )
    db.add(host)
    db.commit()
    db.refresh(host)
    return host


def _cleanup_task(client, task_id, admin_headers):
    client.delete(f"/api/v1/inspection/tasks/{task_id}", headers=admin_headers)


def test_validate_schedule_unit():
    assert validate_schedule("  */5   * * * * ") == "*/5 * * * *"
    assert make_trigger("0 2 * * *").timezone == TIMEZONE
    with pytest.raises(ValueError, match="5 段"):
        validate_schedule("*/5 * * *")
    with pytest.raises(ValueError, match="不合法"):
        validate_schedule("bad * * * *")


def test_task_api_permissions_and_validation(client, db, admin_headers, viewer_headers):
    payload = {
        "name": "每 5 分钟巡检",
        "target_type": "all",
        "schedule": "*/5 * * * *",
        "metrics": ["cpu_percent", "disk_percent"],
        "enabled": True,
    }

    assert client.get("/api/v1/inspection/tasks").status_code == 401
    assert (
        client.post("/api/v1/inspection/tasks", json=payload, headers=viewer_headers).status_code
        == 403
    )
    bad = client.post(
        "/api/v1/inspection/tasks",
        json={**payload, "schedule": "*/5 * * *"},
        headers=admin_headers,
    )
    assert bad.status_code == 422
    bad_metric = client.post(
        "/api/v1/inspection/tasks",
        json={**payload, "metrics": ["nope"]},
        headers=admin_headers,
    )
    assert bad_metric.status_code == 422

    bad_target = client.post(
        "/api/v1/inspection/tasks",
        json={**payload, "target_type": "host", "target_id": 999},
        headers=admin_headers,
    )
    assert bad_target.status_code == 400
    assert "目标主机不存在" in bad_target.json()["detail"]

    created = client.post("/api/v1/inspection/tasks", json=payload, headers=admin_headers)
    assert created.status_code == 201
    task_id = created.json()["id"]
    assert created.json()["target_id"] is None
    assert created.json()["metrics"] == ["cpu_percent", "disk_percent"]

    listed = client.get("/api/v1/inspection/tasks", headers=viewer_headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    patched = client.patch(
        f"/api/v1/inspection/tasks/{task_id}",
        json={"enabled": False, "name": "已停用巡检", "schedule": "0 3 * * *"},
        headers=admin_headers,
    )
    assert patched.status_code == 200
    assert patched.json()["enabled"] is False
    assert patched.json()["name"] == "已停用巡检"

    assert (
        client.delete(f"/api/v1/inspection/tasks/{task_id}", headers=viewer_headers).status_code
        == 403
    )
    deleted = client.delete(f"/api/v1/inspection/tasks/{task_id}", headers=admin_headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/inspection/tasks/{task_id}", headers=admin_headers).status_code == 404


def test_run_task_success_report_and_download(
    client, db, monkeypatch, admin_headers, viewer_headers
):
    host = _create_host(db)
    metrics = {**ALL_METRICS, "disk_percent": 88.0}
    monkeypatch.setattr(
        inspection_service,
        "collect_hosts",
        lambda db_session, hosts, purge=True: _fake_batch(hosts, metrics=metrics),
    )

    created = client.post(
        "/api/v1/inspection/tasks",
        json={
            "name": "主机巡检",
            "target_type": "host",
            "target_id": host.id,
            "schedule": "*/5 * * * *",
            "metrics": None,
            "enabled": True,
        },
        headers=admin_headers,
    )
    assert created.status_code == 201
    task_id = created.json()["id"]

    run = client.post(f"/api/v1/inspection/tasks/{task_id}/run", headers=admin_headers)
    assert run.status_code == 202
    report_id = run.json()["id"]

    report = client.get(
        f"/api/v1/inspection/reports/{report_id}", headers=viewer_headers
    )
    assert report.status_code == 200
    body = report.json()
    assert body["status"] == "success"
    assert body["trigger"] == "manual"
    assert body["summary"]["total"] == 1
    assert body["summary"]["success"] == 1
    assert body["summary"]["failed"] == 0
    assert body["summary"]["abnormal"] == 1
    assert body["summary"]["report_id"] == report_id
    assert body["summary"]["hosts"][0]["hostname"] == "local-01"
    assert body["summary"]["hosts"][0]["abnormal_keys"] == ["disk_percent"]
    assert body["download_url"] == f"/api/v1/inspection/reports/{report_id}/download"

    html_report = client.get(body["download_url"], headers=viewer_headers)
    assert html_report.status_code == 200
    assert "巡检报告" in html_report.text
    assert "local-01" in html_report.text
    assert "磁盘使用率 88.00%" in html_report.text
    assert "inspection-report-" in html_report.headers["content-disposition"]

    listing = client.get("/api/v1/inspection/reports", headers=viewer_headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["id"] == report_id

    file_path = inspection_service.ROOT_DIR / "reports" / f"inspection_{report_id}.html"
    assert file_path.is_file()

    assert (
        client.post(f"/api/v1/inspection/reports/{report_id}/retry", headers=admin_headers).status_code
        == 409
    )

    assert (
        client.delete(f"/api/v1/inspection/tasks/{task_id}", headers=admin_headers).status_code
        == 204
    )
    assert not file_path.exists()
    assert (
        client.get(f"/api/v1/inspection/reports/{report_id}", headers=admin_headers).status_code
        == 404
    )


def test_failed_report_can_be_retried(client, db, monkeypatch, admin_headers):
    host = _create_host(db)
    calls = {"count": 0}

    def fake_collect(db_session, hosts, purge=True):
        calls["count"] += 1
        if calls["count"] == 1:
            return _fake_batch(hosts, success=False, error="timeout")
        return _fake_batch(hosts)

    monkeypatch.setattr(inspection_service, "collect_hosts", fake_collect)

    created = client.post(
        "/api/v1/inspection/tasks",
        json={
            "name": "失败重试巡检",
            "target_type": "all",
            "schedule": "*/5 * * * *",
            "enabled": True,
        },
        headers=admin_headers,
    )
    task_id = created.json()["id"]
    failed_id = client.post(
        f"/api/v1/inspection/tasks/{task_id}/run", headers=admin_headers
    ).json()["id"]

    failed = client.get(f"/api/v1/inspection/reports/{failed_id}", headers=admin_headers).json()
    assert failed["status"] == "failed"
    assert failed["summary"]["failed"] == 1
    assert failed["summary"]["hosts"][0]["error"] == "timeout"
    assert failed["summary"]["hosts"][0]["reasons"] == ["timeout"]

    retry = client.post(
        f"/api/v1/inspection/reports/{failed_id}/retry", headers=admin_headers
    )
    assert retry.status_code == 202
    retry_body = retry.json()
    assert retry_body["trigger"] == "retry"
    assert retry_body["retry_of"] == failed_id
    new_id = retry_body["id"]
    assert new_id != failed_id

    fixed = client.get(f"/api/v1/inspection/reports/{new_id}", headers=admin_headers).json()
    assert fixed["status"] == "success"
    assert fixed["retry_of"] == failed_id
    assert fixed["summary"]["success"] == 1
    assert calls["count"] == 2

    _cleanup_task(client, task_id, admin_headers)


def test_report_with_no_hosts_fails_cleanly(client, admin_headers):
    created = client.post(
        "/api/v1/inspection/tasks",
        json={
            "name": "空范围巡检",
            "target_type": "all",
            "schedule": "*/5 * * * *",
            "enabled": True,
        },
        headers=admin_headers,
    )
    task_id = created.json()["id"]
    report_id = client.post(
        f"/api/v1/inspection/tasks/{task_id}/run", headers=admin_headers
    ).json()["id"]

    report = client.get(f"/api/v1/inspection/reports/{report_id}", headers=admin_headers)
    assert report.status_code == 200
    body = report.json()
    assert body["status"] == "failed"
    assert "目标范围内没有主机" in body["summary"]["error"]
    assert body["download_url"] is None
    assert (
        client.get(f"/api/v1/inspection/reports/{report_id}/download", headers=admin_headers).status_code
        == 404
    )

    _cleanup_task(client, task_id, admin_headers)


def test_scheduler_sync_jobs(db, monkeypatch):
    db.add(
        InspectionTask(
            name="定时巡检",
            target_type="all",
            schedule="*/5 * * * *",
            enabled=True,
        )
    )
    db.commit()
    task = db.scalar(select(InspectionTask))
    assert task is not None

    sched = BackgroundScheduler(timezone=TIMEZONE)
    sched.start()
    try:
        assert sync_jobs(db, sched=sched) == 1
        job = sched.get_job(f"{JOB_PREFIX}{task.id}")
        assert job is not None
        assert job.id == f"{JOB_PREFIX}{task.id}"

        task.enabled = False
        db.commit()
        assert sync_jobs(db, sched=sched) == 0
        assert sched.get_job(f"{JOB_PREFIX}{task.id}") is None
    finally:
        sched.shutdown(wait=False)


def test_web_inspection_flow_and_viewer_permissions(
    client, db, monkeypatch, admin_headers
):
    host = _create_host(db, hostname="web-01", ip="127.0.0.1")
    monkeypatch.setattr(
        inspection_service,
        "collect_hosts",
        lambda db_session, hosts, purge=True: _fake_batch(hosts),
    )

    _login_ui(client)
    page = client.get("/inspection")
    assert page.status_code == 200
    assert "新建巡检任务" in page.text

    created = client.post(
        "/inspection/tasks/new",
        data={
            "name": "页面巡检",
            "target": "all",
            "schedule": "*/5 * * * *",
            "metrics": ["cpu_percent", "mem_percent"],
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert created.headers["location"] == "/inspection?msg=created"

    db.rollback()
    task = db.scalar(select(InspectionTask).where(InspectionTask.name == "页面巡检"))
    assert task is not None
    assert task.target_type == "all"
    assert task.metrics == ["cpu_percent", "mem_percent"]
    assert client.get(f"/inspection/tasks/{task.id}/edit").status_code == 200

    run = client.post(
        f"/inspection/tasks/{task.id}/run", follow_redirects=False
    )
    assert run.status_code == 303
    db.rollback()
    report = db.scalar(
        select(InspectionReport).where(InspectionReport.task_id == task.id)
    )
    assert report is not None
    assert report.status == "success"
    assert report.html_path is not None

    page = client.get(f"/inspection?task_id={task.id}")
    assert page.status_code == 200
    assert "页面巡检" in page.text
    assert f"/inspection/reports/{report.id}" in page.text

    report_page = client.get(f"/inspection/reports/{report.id}")
    assert report_page.status_code == 200
    assert "web-01" in report_page.text

    download = client.get(f"/inspection/reports/{report.id}/download")
    assert download.status_code == 200
    assert "web-01" in download.text

    invalid = client.post(
        "/inspection/tasks/new",
        data={
            "name": "坏巡检",
            "target": "all",
            "schedule": "*/5 * * *",
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert invalid.status_code == 200
    assert "cron 表达式必须是 5 段" in invalid.text

    client.post("/logout")
    _login_ui(client, VIEWER)
    viewer_page = client.get("/inspection")
    assert viewer_page.status_code == 200
    assert "新建巡检任务" not in viewer_page.text
    assert "立即执行" not in viewer_page.text
    assert client.get("/inspection/tasks/new").status_code == 403
    assert (
        client.post(f"/inspection/tasks/{task.id}/run").status_code == 403
    )
    assert (
        client.post(f"/inspection/tasks/{task.id}/delete").status_code == 403
    )
    assert (
        client.get(f"/inspection/reports/{report.id}").status_code == 200
    )
    assert (
        client.get(f"/inspection/reports/{report.id}/download").status_code == 200
    )

    _cleanup_task(client, task.id, admin_headers)
