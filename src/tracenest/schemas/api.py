"""Request/response models for the public REST API (v1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from tracenest.schemas.events import SLUG_PATTERN


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: Any | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class Page(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[Any]


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    slug: str | None = Field(None, pattern=SLUG_PATTERN)
    description: str | None = Field(None, max_length=2000)


class ProjectUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=128)
    description: str | None = Field(None, max_length=2000)


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    slug: str
    description: str | None
    created_at: datetime
    updated_at: datetime


class ApiKeyCreate(BaseModel):
    scopes: list[str] = Field(default_factory=lambda: ["ingest", "read"])
    label: str | None = Field(None, max_length=128)


class ApiKeyCreated(BaseModel):
    id: str
    key: str = Field(..., description="Shown once. Only a SHA-256 hash is stored.")
    scopes: list[str]


class TraceCreate(BaseModel):
    """Manually create an (empty, running) trace."""

    project: str = Field("default", pattern=SLUG_PATTERN)
    name: str = Field(..., min_length=1, max_length=256)
    trace_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_\-]{8,64}$")
    environment: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=50)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TraceOut(BaseModel):
    id: str
    project_id: str
    project: str | None = None
    environment: str | None = None
    name: str
    status: str
    started_at: datetime
    ended_at: datetime | None
    duration_ms: float | None
    metadata: dict[str, Any]
    tags: list[str]
    span_count: int
    error_count: int
    total_tokens: int | None
    cost_usd: float | None
    created_at: datetime


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    retention_days: int | None = Field(None, ge=1)
    max_payload_bytes: int | None = Field(None, ge=1024)
    redaction: dict[str, Any] | None = None
    capture: dict[str, Any] | None = None
    log_level: str | None = None
