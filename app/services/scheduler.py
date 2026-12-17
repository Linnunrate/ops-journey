"""APScheduler integration for inspection tasks and alert evaluation."""

from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.schedule import TIMEZONE, make_trigger
from app.db.session import SessionLocal
from app.models.inspection import InspectionTask
from app.services.alert_evaluator import evaluate_rules
from app.services.inspection_service import create_report, run_report

JOB_PREFIX = "inspection:"
ALERT_JOB_ID = "alerts:evaluate"
scheduler = BackgroundScheduler(timezone=TIMEZONE, daemon=True)


def _scheduled_run(task_id: int) -> None:
    """Create a pending report and execute it in the scheduler worker thread."""
    db = SessionLocal()
    report_id: int | None = None
    try:
        task = db.get(InspectionTask, task_id)
        if task is None or not task.enabled:
            return
        report = create_report(db, task, trigger="scheduled")
        report_id = report.id
    except Exception:
        db.rollback()
        return
    finally:
        db.close()

    if report_id is not None:
        try:
            run_report(report_id)
        except Exception:
            # run_report records its own failure state; never kill the worker.
            return


def _scheduled_alert_evaluation() -> None:
    """Run alert evaluation in the scheduler worker thread."""
    db = SessionLocal()
    try:
        evaluate_rules(db)
    except Exception:
        db.rollback()
    finally:
        db.close()


def sync_jobs(
    db: Session,
    *,
    sched: BackgroundScheduler | None = None,
) -> int:
    """Add/update/remove inspection jobs to match enabled tasks in the DB."""
    target = sched or scheduler
    if not target.running:
        return 0

    tasks = list(
        db.scalars(
            select(InspectionTask)
            .where(InspectionTask.enabled.is_(True))
            .order_by(InspectionTask.id)
        )
    )
    desired: dict[str, tuple[InspectionTask, object]] = {}
    for task in tasks:
        try:
            trigger = make_trigger(task.schedule)
        except ValueError:
            continue
        desired[f"{JOB_PREFIX}{task.id}"] = (task, trigger)

    existing = {
        job.id for job in target.get_jobs() if job.id.startswith(JOB_PREFIX)
    }
    for job_id in existing - set(desired):
        target.remove_job(job_id)
    for job_id, (task, trigger) in desired.items():
        target.add_job(
            _scheduled_run,
            trigger=trigger,
            args=[task.id],
            id=job_id,
            name=f"inspection-{task.id}",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )
    return len(desired)


def register_alert_job(sched: BackgroundScheduler | None = None) -> None:
    """Register the every-minute alert evaluation job."""
    target = sched or scheduler
    if not target.running:
        return
    target.add_job(
        _scheduled_alert_evaluation,
        trigger=IntervalTrigger(minutes=1),
        id=ALERT_JOB_ID,
        name="alert-evaluator",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
        misfire_grace_time=60,
    )


def start_scheduler() -> bool:
    if not settings.scheduler_enabled:
        return False
    if not scheduler.running:
        scheduler.start()
    with SessionLocal() as db:
        sync_jobs(db)
    register_alert_job()
    return True


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


def sync_scheduler(db: Session | None = None) -> int:
    """Sync jobs after task changes; start the scheduler lazily if needed."""
    if not settings.scheduler_enabled:
        return 0
    if not scheduler.running:
        return 1 if start_scheduler() else 0
    if db is not None:
        return sync_jobs(db)
    with SessionLocal() as session:
        return sync_jobs(session)


def scheduled_job_ids() -> list[str]:
    if not scheduler.running:
        return []
    return sorted(
        job.id
        for job in scheduler.get_jobs()
        if job.id.startswith(JOB_PREFIX) or job.id == ALERT_JOB_ID
    )
