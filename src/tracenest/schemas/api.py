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


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------

class SpanOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    span_id: str = Field(..., min_length=1, max_length=64)
    override_type: str = Field(
        ...,
        description="input | output | tool_response | model_response",
        pattern="^(input|output|tool_response|model_response)$",
    )
    value: Any = Field(..., description="Replacement value (JSON-serialisable).")


class ReplayCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_trace_id: str = Field(..., min_length=1, max_length=64)
    mode: str = Field(
        "playback",
        description="playback | branch | deterministic",
        pattern="^(playback|branch|deterministic)$",
    )
    overrides: list[SpanOverride] = Field(
        default_factory=list,
        description="Span-level overrides (branch mode only).",
        max_length=500,
    )
    configuration: dict[str, Any] = Field(
        default_factory=dict,
        description="Optional mode-specific configuration snapshot.",
    )


class ReplayOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    source_trace_id: str
    mode: str
    status: str
    configuration: dict[str, Any]
    replay_trace_id: str | None
    result: dict[str, Any] | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None


class SpanDiff(BaseModel):
    source_span_id: str
    branch_span_id: str
    name: str
    span_type: str
    orig_status: str | None
    orig_duration_ms: float | None
    orig_error_type: str | None
    branch_status: str | None
    branch_duration_ms: float | None
    branch_error_type: str | None
    input_changed: bool
    output_changed: bool
    override_applied: bool
    orig_input: Any = None
    branch_input: Any = None
    orig_output: Any = None
    branch_output: Any = None
    input_diff: list[str] = Field(default_factory=list)
    output_diff: list[str] = Field(default_factory=list)


class ReplayDiff(BaseModel):
    replay_id: str
    source_trace_id: str
    mode: str
    replay_trace_id: str | None
    spans: list[SpanDiff]


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------

EVALUATOR_TYPE_PATTERN = (
    "^(exact_match|contains|regex|json_schema|required_fields"
    "|numeric_threshold|latency_threshold|tool_call_correctness"
    "|custom_python|llm_judge)$"
)


class EvaluationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=128)
    evaluator_type: str = Field(..., pattern=EVALUATOR_TYPE_PATTERN)
    configuration: dict[str, Any] = Field(default_factory=dict)


class EvaluationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    name: str
    evaluator_type: str
    configuration: dict[str, Any]
    created_at: datetime


class DatasetItemIn(BaseModel):
    input: Any = Field(..., description="Input data for this evaluation item.")
    expected_output: Any = Field(None, description="Expected output for comparison.")
    metadata: dict[str, Any] = Field(default_factory=dict)


class DatasetItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    input: Any
    expected_output: Any
    metadata: dict[str, Any]


class DatasetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=128)
    items: list[DatasetItemIn] = Field(default_factory=list, max_length=10000)


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    name: str
    version: int
    created_at: datetime
    item_count: int = 0
    items: list[DatasetItemOut] = Field(default_factory=list)


class ExperimentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=128)
    dataset_id: str = Field(..., min_length=1, max_length=32)
    evaluator_ids: list[str] = Field(..., min_length=1, max_length=50)
    trace_ids: list[str] = Field(default_factory=list, max_length=10000)
    configuration: dict[str, Any] = Field(default_factory=dict)


class EvaluationResultOut(BaseModel):
    id: str
    evaluation_id: str
    evaluator_name: str
    evaluator_type: str
    trace_id: str | None
    dataset_item_id: str | None
    score: float | None
    passed: bool
    reason: str
    details: dict[str, Any]
    created_at: datetime


class ExperimentSummary(BaseModel):
    total_results: int
    pass_count: int
    fail_count: int
    avg_score: float | None
    by_evaluator: dict[str, dict[str, Any]]


class ExperimentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    dataset_id: str
    name: str
    configuration: dict[str, Any]
    status: str
    created_at: datetime
    results: list[EvaluationResultOut] = Field(default_factory=list)
    summary: ExperimentSummary | None = None
