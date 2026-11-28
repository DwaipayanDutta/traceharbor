"""Versioned ingestion event contract (schema_version "1").

Unknown fields are *preserved* (``extra="allow"``) rather than discarded so the
contract can evolve and third-party attributes survive round trips.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION: Literal["1"] = "1"
ID_PATTERN = r"^[A-Za-z0-9_\-]{8,64}$"
SLUG_PATTERN = r"^[a-z0-9][a-z0-9_\-]{0,62}$"

EventType = Literal["trace.start", "trace.end", "span.start", "span.end", "span.event"]
Status = Literal["running", "ok", "error", "cancelled"]


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


class ErrorInfo(_Open):
    type: str = Field("Error", max_length=256)
    message: str = Field("", max_length=20_000)
    stacktrace: str | None = Field(None, max_length=100_000)


class TraceStartData(_Open):
    name: str = Field(..., min_length=1, max_length=256)
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=50)


class TraceEndData(_Open):
    status: Literal["ok", "error", "cancelled"] = "ok"
    duration_ms: float | None = Field(None, ge=0)


class SpanStartData(_Open):
    name: str = Field(..., min_length=1, max_length=256)
    span_type: str = Field("custom", min_length=1, max_length=64)
    parent_span_id: str | None = Field(None, pattern=ID_PATTERN)
    attributes: dict[str, Any] = Field(default_factory=dict)


class SpanEndData(_Open):
    status: Literal["ok", "error", "cancelled"] = "ok"
    duration_ms: float | None = Field(None, ge=0)
    attributes: dict[str, Any] = Field(default_factory=dict)
    error: ErrorInfo | None = None
    links: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class SpanEventData(_Open):
    name: str = Field(..., min_length=1, max_length=256)
    payload: dict[str, Any] = Field(default_factory=dict)


DATA_MODELS: dict[str, type[BaseModel]] = {
    "trace.start": TraceStartData,
    "trace.end": TraceEndData,
    "span.start": SpanStartData,
    "span.end": SpanEndData,
    "span.event": SpanEventData,
}


class Event(BaseModel):
    model_config = ConfigDict(extra="allow")

    event_id: str = Field(..., pattern=ID_PATTERN)
    type: EventType
    trace_id: str = Field(..., pattern=ID_PATTERN)
    span_id: str | None = Field(None, pattern=ID_PATTERN)
    timestamp: datetime
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("timestamp")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        return v.replace(tzinfo=UTC) if v.tzinfo is None else v.astimezone(UTC)


class SdkInfo(_Open):
    name: str = Field("unknown", max_length=64)
    version: str = Field("", max_length=32)


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    schema_version: Literal["1"] = SCHEMA_VERSION
    project: str = Field("default", pattern=SLUG_PATTERN)
    environment: str | None = Field(None, min_length=1, max_length=64)
    sdk: SdkInfo | None = None
    events: list[Event] = Field(..., min_length=1, max_length=2000)


class RejectedEvent(BaseModel):
    event_id: str
    reason: str


class IngestResponse(BaseModel):
    accepted: int
    duplicates: int
    rejected: list[RejectedEvent] = Field(default_factory=list)
