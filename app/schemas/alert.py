from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.metrics import METRIC_KEYS

Operator = Literal[">", ">=", "<", "<=", "=="]
Severity = Literal["P1", "P2", "P3"]
Channel = Literal["dingtalk", "wecom"]


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("name cannot be empty")
    return value


def _validate_metric(value: str) -> str:
    if value not in METRIC_KEYS:
        raise ValueError(f"metric must be one of: {', '.join(METRIC_KEYS)}")
    return value


class AlertRuleBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    metric: str = Field(max_length=32)
    operator: Operator
    threshold: float = Field(ge=0)
    duration: int = Field(default=1, ge=1, le=60)
    severity: Severity = "P2"
    silence_minutes: int = Field(default=5, ge=0, le=1440)
    channels: list[Channel] = Field(
        default_factory=lambda: ["dingtalk"],
        min_length=1,
        max_length=2,
    )
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return _clean_name(value)

    @field_validator("metric")
    @classmethod
    def _metric(cls, value: str) -> str:
        return _validate_metric(value)


class AlertRuleCreate(AlertRuleBase):
    pass


class AlertRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    metric: str | None = Field(default=None, max_length=32)
    operator: Operator | None = None
    threshold: float | None = Field(default=None, ge=0)
    duration: int | None = Field(default=None, ge=1, le=60)
    severity: Severity | None = None
    silence_minutes: int | None = Field(default=None, ge=0, le=1440)
    channels: list[Channel] | None = Field(default=None, min_length=1, max_length=2)
    enabled: bool | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)

    @field_validator("metric")
    @classmethod
    def _metric(cls, value: str | None) -> str | None:
        return None if value is None else _validate_metric(value)


class AlertRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    metric: str
    operator: str
    threshold: float
    duration: int
    severity: str
    silence_minutes: int
    channels: list[str] | None = None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class AlertRuleList(BaseModel):
    items: list[AlertRuleOut]
    total: int
    page: int
    page_size: int
