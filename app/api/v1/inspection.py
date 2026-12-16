from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.inspection import InspectionReport, InspectionTask
from app.models.user import User
from app.schemas.inspection import (
    InspectionReportList,
    InspectionReportOut,
    InspectionTaskCreate,
    InspectionTaskList,
    InspectionTaskOut,
    InspectionTaskUpdate,
)
from app.services.inspection_service import (
    InspectionError,
    create_report,
    create_task,
    delete_task,
    list_reports,
    list_tasks,
    report_file,
    report_out,
    retry_report,
    run_report,
    update_task,
)
from app.services.scheduler import sync_scheduler

task_router = APIRouter(prefix="/inspection/tasks", tags=["inspection"])
report_router = APIRouter(prefix="/inspection/reports", tags=["inspection"])


def _task_or_404(db: Session, task_id: int) -> InspectionTask:
    task = db.get(InspectionTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Inspection task not found")
    return task


def _report_or_404(db: Session, report_id: int) -> InspectionReport:
    report = db.get(InspectionReport, report_id)
    if report is None:
        raise HTTPException(status_code=404, detail="Inspection report not found")
    return report


@task_router.get("", response_model=InspectionTaskList, summary="List inspection tasks")
def get_tasks(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InspectionTaskList:
    items = list_tasks(db)
    return InspectionTaskList(
        total=len(items),
        items=[InspectionTaskOut.model_validate(item) for item in items],
    )


@task_router.post(
    "",
    response_model=InspectionTaskOut,
    status_code=201,
    summary="Create inspection task",
)
def add_task(
    payload: InspectionTaskCreate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> InspectionTaskOut:
    try:
        task = create_task(db, payload)
    except InspectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sync_scheduler(db)
    return InspectionTaskOut.model_validate(task)


@task_router.get(
    "/{task_id}",
    response_model=InspectionTaskOut,
    summary="Get inspection task",
)
def get_task(
    task_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InspectionTaskOut:
    return InspectionTaskOut.model_validate(_task_or_404(db, task_id))


@task_router.patch(
    "/{task_id}",
    response_model=InspectionTaskOut,
    summary="Update inspection task",
)
def patch_task(
    task_id: int,
    payload: InspectionTaskUpdate,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> InspectionTaskOut:
    task = _task_or_404(db, task_id)
    try:
        task = update_task(db, task, payload)
    except InspectionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sync_scheduler(db)
    return InspectionTaskOut.model_validate(task)


@task_router.delete(
    "/{task_id}",
    status_code=204,
    summary="Delete inspection task",
)
def remove_task(
    task_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> Response:
    task = _task_or_404(db, task_id)
    delete_task(db, task)
    sync_scheduler(db)
    return Response(status_code=204)


@task_router.post(
    "/{task_id}/run",
    response_model=InspectionReportOut,
    status_code=202,
    summary="Run inspection task now",
)
def run_task(
    task_id: int,
    background_tasks: BackgroundTasks,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> InspectionReportOut:
    task = _task_or_404(db, task_id)
    report = create_report(db, task, trigger="manual")
    background_tasks.add_task(run_report, report.id)
    return report_out(report)


@report_router.get("", response_model=InspectionReportList, summary="List inspection reports")
def get_reports(
    task_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InspectionReportList:
    items = list_reports(db, task_id=task_id, limit=limit)
    count_stmt = select(func.count()).select_from(InspectionReport)
    if task_id is not None:
        count_stmt = count_stmt.where(InspectionReport.task_id == task_id)
    total = int(db.scalar(count_stmt) or 0)
    return InspectionReportList(
        total=total,
        items=[report_out(item) for item in items],
    )


@report_router.get(
    "/{report_id}",
    response_model=InspectionReportOut,
    summary="Get inspection report",
)
def get_report(
    report_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InspectionReportOut:
    return report_out(_report_or_404(db, report_id))


@report_router.get(
    "/{report_id}/download",
    summary="Download inspection report HTML",
)
def download_report(
    report_id: int,
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponse:
    report = _report_or_404(db, report_id)
    path = report_file(report)
    if path is None:
        raise HTTPException(status_code=404, detail="Report file not found")
    return FileResponse(
        path,
        media_type="text/html",
        filename=f"inspection-report-{report.id}.html",
    )


@report_router.post(
    "/{report_id}/retry",
    response_model=InspectionReportOut,
    status_code=202,
    summary="Retry a failed inspection report",
)
def retry(
    report_id: int,
    background_tasks: BackgroundTasks,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> InspectionReportOut:
    _report_or_404(db, report_id)
    try:
        report = retry_report(db, report_id)
    except InspectionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(run_report, report.id)
    return report_out(report)
