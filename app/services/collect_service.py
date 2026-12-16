import time
from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.host import Host
from app.models.metric import Metric
from app.schemas.collect import BatchCollectResult, HostCollectResult
from app.services import collector

DEFAULT_RETENTION_DAYS = 7


def purge_old_metrics(
    db: Session,
    *,
    days: int | None = None,
    commit: bool = True,
) -> int:
    retained_days = days if days is not None else DEFAULT_RETENTION_DAYS
    cutoff = datetime.now() - timedelta(days=retained_days)
    result = db.execute(delete(Metric).where(Metric.collected_at < cutoff))
    if commit:
        db.commit()
    return int(result.rowcount or 0)


def collect_hosts(
    db: Session,
    hosts: list[Host],
    *,
    purge: bool = True,
    concurrency: int | None = None,
) -> BatchCollectResult:
    started = time.monotonic()

    raw_results = collector.collect_hosts(
        db,
        hosts,
        concurrency=concurrency or collector.MAX_WORKERS,
    )
    purged = purge_old_metrics(db, commit=True) if purge else 0

    results = [
        HostCollectResult(
            host_id=item.host_id,
            hostname=item.hostname,
            ip=item.ip,
            success=item.error is None,
            status=item.status,
            error=item.error,
            metrics=item.metrics,
            collected_at=item.collected_at,
        )
        for item in raw_results
    ]
    success = sum(1 for item in results if item.success)
    return BatchCollectResult(
        total=len(results),
        success=success,
        failed=len(results) - success,
        duration_ms=int((time.monotonic() - started) * 1000),
        purged=purged,
        results=results,
    )
