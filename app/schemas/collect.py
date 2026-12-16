from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class BatchCollectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host_ids: list[int] | None = None
    purge_expired: bool = True


class HostCollectResult(BaseModel):
    host_id: int
    hostname: str
    ip: str
    success: bool
    status: str
    error: str | None = None
    metrics: dict[str, float] = Field(default_factory=dict)
    collected_at: datetime | None = None


class BatchCollectResult(BaseModel):
    total: int
    success: int
    failed: int
    duration_ms: int
    purged: int = 0
    results: list[HostCollectResult] = Field(default_factory=list)


class MetricOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    host_id: int
    metric: str
    value: float
    collected_at: datetime


class HostMetricList(BaseModel):
    host_id: int
    total: int
    items: list[MetricOut]


class CleanupResult(BaseModel):
    deleted: int
    retained_days: int
