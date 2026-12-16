from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_role
from app.db.session import get_db
from app.models.host import Host
from app.models.metric import Metric
from app.models.user import User
from app.schemas.collect import (
    BatchCollectRequest,
    BatchCollectResult,
    CleanupResult,
    HostCollectResult,
    HostMetricList,
    MetricOut,
)
from app.services.collect_service import collect_hosts, purge_old_metrics

host_collect_router = APIRouter(prefix="/hosts", tags=["collect"])
collect_router = APIRouter(prefix="/collect", tags=["collect"])
metrics_router = APIRouter(prefix="/metrics", tags=["metrics"])


def _get_host_or_404(db: Session, host_id: int) -> Host:
    host = db.get(Host, host_id)
    if host is None:
        raise HTTPException(status_code=404, detail="Host not found")
    return host


@host_collect_router.post(
    "/{host_id}/collect",
    response_model=HostCollectResult,
    summary="Collect host",
)
def collect_host(
    host_id: int,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> HostCollectResult:
    host = _get_host_or_404(db, host_id)
    return collect_hosts(db, [host], purge=False).results[0]


@collect_router.post("", response_model=BatchCollectResult, summary="Collect hosts")
def collect_batch(
    payload: BatchCollectRequest,
    _: User = Depends(require_role("admin", "operator")),
    db: Session = Depends(get_db),
) -> BatchCollectResult:
    if payload.host_ids is None:
        hosts = list(db.scalars(select(Host).order_by(Host.id)))
    elif not payload.host_ids:
        hosts = []
    else:
        hosts = list(
            db.scalars(
                select(Host)
                .where(Host.id.in_(payload.host_ids))
                .order_by(Host.id)
            )
        )
        missing = set(payload.host_ids) - {host.id for host in hosts}
        if missing:
            raise HTTPException(
                status_code=404,
                detail=f"Host not found: {sorted(missing)}",
            )
    return collect_hosts(db, hosts, purge=payload.purge_expired)


@host_collect_router.get(
    "/{host_id}/metrics",
    response_model=HostMetricList,
    summary="Host metrics",
)
def host_metrics(
    host_id: int,
    metric: str | None = Query(default=None, max_length=32),
    hours: int = Query(default=24, ge=1, le=168),
    limit: int = Query(default=500, ge=1, le=2000),
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HostMetricList:
    host = _get_host_or_404(db, host_id)
    since = datetime.now() - timedelta(hours=hours)
    stmt = select(Metric).where(
        Metric.host_id == host.id,
        Metric.collected_at >= since,
    )
    if metric:
        stmt = stmt.where(Metric.metric == metric)
    items = list(
        db.scalars(stmt.order_by(Metric.collected_at.desc()).limit(limit))
    )
    return HostMetricList(
        host_id=host_id,
        total=len(items),
        items=[MetricOut.model_validate(item) for item in items],
    )


@metrics_router.post(
    "/cleanup",
    response_model=CleanupResult,
    summary="Cleanup expired metrics",
)
def cleanup_metrics(
    days: int = Query(default=7, ge=1, le=365),
    _: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
) -> CleanupResult:
    deleted = purge_old_metrics(db, days=days)
    return CleanupResult(deleted=deleted, retained_days=days)
