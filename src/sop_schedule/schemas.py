from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    org_id: str
    site_id: str | None = None
    trigger_config: dict[str, Any]


class TemplatePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = None
    trigger_config: dict[str, Any] | None = None


class DryRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheduled_for: datetime | None = None


class InstanceOut(BaseModel):
    id: str
    object_type: str
    object_key: str
    object_label: str | None
    scheduled_for: datetime
    triggered_at: datetime
    status: str
    named_query: str


class TemplateOut(BaseModel):
    id: str
    org_id: str
    name: str
    status: str
    trigger_config: dict[str, Any]
    normalized: dict[str, Any]
    next_run_at: datetime | None
