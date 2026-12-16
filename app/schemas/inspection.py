from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.metrics import METRIC_KEYS
from app.core.schedule import validate_schedule

TargetType = Literal["all", "group", "host"]


def _clean_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise ValueError("任务名称不能为空")
    return name


def _clean_schedule(value: str) -> str:
    return validate_schedule(value)


def _clean_metrics(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    unknown = [item for item in value if item not in METRIC_KEYS]
    if unknown:
        raise ValueError(f"未知指标：{', '.join(unknown)}")
    selected = [key for key in METRIC_KEYS if key in set(value)]
    return selected or None


class InspectionTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    target_type: TargetType = "all"
    target_id: int | None = Field(default=None, ge=1)
    schedule: str = Field(min_length=1, max_length=64)
    metrics: list[str] | None = None
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("schedule")
    @classmethod
    def validate_schedule_value(cls, value: str) -> str:
        return _clean_schedule(value)

    @field_validator("metrics")
    @classmethod
    def validate_metrics_value(cls, value: list[str] | None) -> list[str] | None:
        return _clean_metrics(value)

    @model_validator(mode="after")
    def validate_target(self) -> "InspectionTaskCreate":
        if self.target_type == "all":
            self.target_id = None
        elif self.target_id is None:
            raise ValueError("请选择目标主机或分组")
        return self


class InspectionTaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    target_type: TargetType | None = None
    target_id: int | None = Field(default=None, ge=1)
    schedule: str | None = Field(default=None, min_length=1, max_length=64)
    metrics: list[str] | None = None
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        return _clean_name(value) if value is not None else None

    @field_validator("schedule")
    @classmethod
    def validate_schedule_value(cls, value: str | None) -> str | None:
        return _clean_schedule(value) if value is not None else None

    @field_validator("metrics")
    @classmethod
    def validate_metrics_value(cls, value: list[str] | None) -> list[str] | None:
        return _clean_metrics(value)


class InspectionTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    target_type: TargetType
    target_id: int | None
    schedule: str
    metrics: list[str] | None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class InspectionTaskList(BaseModel):
    total: int
    items: list[InspectionTaskOut]


class InspectionReportOut(BaseModel):
    id: int
    task_id: int
    task_name: str
    status: str
    trigger: str = "manual"
    retry_of: int | None = None
    summary: dict | None = None
    html_path: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    download_url: str | None = None


class InspectionReportList(BaseModel):
    total: int
    items: list[InspectionReportOut]
