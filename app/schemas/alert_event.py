from datetime import datetime

from pydantic import BaseModel


class AlertEventOut(BaseModel):
    id: int
    rule_id: int
    rule_name: str
    severity: str
    host_id: int
    hostname: str
    ip: str
    metric: str
    value: float | None = None
    status: str
    triggered_at: datetime
    acknowledged_by: int | None = None
    acknowledged_by_name: str | None = None
    acknowledged_at: datetime | None = None


class AlertEventList(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[AlertEventOut]
