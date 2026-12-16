import ipaddress
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

AuthType = Literal["password", "key"]


def _normalize_tags(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None

    result: list[str] = []
    for raw in value:
        tag = raw.strip()
        if not tag:
            continue
        if len(tag) > 32:
            raise ValueError("tag too long (max 32)")
        if tag not in result:
            result.append(tag)
    return result


def _normalize_ip(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError as exc:
        raise ValueError("invalid IP address") from exc


class HostBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str = Field(min_length=1, max_length=128)
    ip: str = Field(min_length=1, max_length=45)
    ssh_port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64)
    auth_type: AuthType = "password"
    group_id: int | None = Field(default=None, ge=1)
    tags: list[str] | None = Field(default=None, max_length=20)
    remark: str | None = Field(default=None, max_length=255)

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, value: str) -> str:
        normalized = _normalize_ip(value)
        assert normalized is not None
        return normalized

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_tags(value)


class HostCreate(HostBase):
    secret: str | None = Field(default=None, max_length=4096)


class HostUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str | None = Field(default=None, min_length=1, max_length=128)
    ip: str | None = Field(default=None, min_length=1, max_length=45)
    ssh_port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, min_length=1, max_length=64)
    auth_type: AuthType | None = None
    group_id: int | None = Field(default=None, ge=1)
    tags: list[str] | None = Field(default=None, max_length=20)
    remark: str | None = Field(default=None, max_length=255)
    secret: str | None = Field(default=None, max_length=4096)

    @field_validator("ip")
    @classmethod
    def validate_ip(cls, value: str | None) -> str | None:
        return _normalize_ip(value)

    @field_validator("tags")
    @classmethod
    def validate_tags(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_tags(value)


class HostOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hostname: str
    ip: str
    ssh_port: int
    username: str
    auth_type: str
    group_id: int | None
    tags: list[str] | None
    status: str
    remark: str | None
    last_collected_at: datetime | None = None
    last_error: str | None = None
    has_secret: bool = False
    created_at: datetime
    updated_at: datetime


class HostList(BaseModel):
    items: list[HostOut]
    total: int
    page: int
    page_size: int


class HostImportError(BaseModel):
    row: int
    field: str
    message: str


class HostImportResult(BaseModel):
    imported: int
    total: int
    errors: list[HostImportError] = Field(default_factory=list)
