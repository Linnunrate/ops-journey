from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class GroupBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    parent_id: int | None = Field(default=None, ge=1)
    description: str | None = Field(default=None, max_length=255)


class GroupCreate(GroupBase):
    pass


class GroupUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=64)
    parent_id: int | None = Field(default=None, ge=1)
    description: str | None = Field(default=None, max_length=255)


class GroupNode(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    parent_id: int | None
    description: str | None
    host_count: int = 0
    children: list["GroupNode"] = Field(default_factory=list)


GroupNode.model_rebuild()
