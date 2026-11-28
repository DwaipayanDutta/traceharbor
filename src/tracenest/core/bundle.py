"""Trace bundle export/import (``tracenest.bundle`` v1).

Bundles are plain JSON and are treated as untrusted data: they are validated
against strict models, size-limited, and never executed or unpickled.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest._version import __version__
from tracenest.artifacts.store import ArtifactStore, StorageError
from tracenest.config import Settings
from tracenest.core.ingestion import get_or_create_project, redactor_from_settings
from tracenest.core.serialization import bounded_json
from tracenest.core.tracing import read_artifact
from tracenest.schemas.events import ID_PATTERN, SLUG_PATTERN
from tracenest.storage.models import Artifact, Project, Span, SpanEvent, Trace

BUNDLE_FORMAT = "tracenest.bundle"
BUNDLE_VERSION = 1


class BundleError(Exception):
    pass


def _dt(v: datetime | None) -> str | None:
    return v.isoformat() if v else None


def export_bundle(
    session: Session, store: ArtifactStore, trace: Trace, project_slug: str, settings: Settings, redact: bool = True
) -> Iterator[str]:
    """Yield the bundle as JSON text chunks (spans are streamed, never all in memory at once)."""
    red = redactor_from_settings(settings)
    r = (lambda v: red.redact(v)) if redact else (lambda v: v)
    head = {
        "format": BUNDLE_FORMAT, "version": BUNDLE_VERSION, "exported_by": f"tracenest {__version__}",
        "sanitized": redact, "project": project_slug,
        "trace": {
            "id": trace.id, "name": trace.name, "status": trace.status, "started_at": _dt(trace.started_at),
            "ended_at": _dt(trace.ended_at), "duration_ms": trace.duration_ms,
            "metadata": r(trace.meta or {}), "tags": trace.tags or [],
        },
    }
    text = json.dumps(head, default=str)
    yield text[:-1] + ',"spans":['
    first = True
    stmt = select(Span).where(Span.trace_id == trace.id).order_by(Span.started_at, Span.id).execution_options(yield_per=200)
    for sp in session.scalars(stmt):
        item = {
            "id": sp.id, "parent_span_id": sp.parent_span_id, "name": sp.name, "span_type": sp.span_type,
            "status": sp.status, "started_at": _dt(sp.started_at), "ended_at": _dt(sp.ended_at),
            "duration_ms": sp.duration_ms, "attributes": r(sp.attributes or {}),
            "input": r(read_artifact(session, store, sp.input_reference)),
            "output": r(read_artifact(session, store, sp.output_reference)),
            "error": r(read_artifact(session, store, sp.error_reference)),
            "events": [
                {"type": e.event_type, "payload": r(e.payload), "timestamp": _dt(e.timestamp)}
                for e in session.scalars(select(SpanEvent).where(SpanEvent.span_id == sp.id, SpanEvent.trace_id == trace.id))
            ],
        }
        yield ("" if first else ",") + json.dumps(item, default=str)
        first = False
    yield "]}"


class _BSpan(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(..., pattern=ID_PATTERN)
    parent_span_id: str | None = Field(None, pattern=ID_PATTERN)
    name: str = Field(..., min_length=1, max_length=256)
    span_type: str = Field("custom", max_length=64)
    status: str = Field("ok", pattern=r"^(running|ok|error|cancelled)$")
    started_at: datetime
    ended_at: datetime | None = None
    duration_ms: float | None = Field(None, ge=0)
    attributes: dict[str, Any] = Field(default_factory=dict)
    input: Any | None = None
    output: Any | None = None
    error: dict[str, Any] | None = None
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=1000)


class _BTrace(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(..., pattern=ID_PATTERN)
    name: str = Field(..., min_length=1, max_length=256)
    status: str = Field("ok", pattern=r"^(running|ok|error|cancelled)$")
    started_at: datetime
    ended_at: datetime | None = None
    duration_ms: float | None = Field(None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list, max_length=50)


class _Bundle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    format: str
    version: int
    project: str = Field("default", pattern=SLUG_PATTERN)
    trace: _BTrace
    spans: list[_BSpan] = Field(..., max_length=100_000)


def parse_bundle(raw: bytes, max_bytes: int) -> _Bundle:
    if len(raw) > max_bytes:
        raise BundleError(f"bundle exceeds the {max_bytes} byte limit")
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise BundleError("bundle is not valid UTF-8 JSON") from exc
    if not isinstance(doc, dict) or doc.get("format") != BUNDLE_FORMAT:
        raise BundleError(f"not a {BUNDLE_FORMAT} file")
    if doc.get("version") != BUNDLE_VERSION:
        raise BundleError(f"unsupported bundle version: {doc.get('version')!r}")
    try:
        return _Bundle.model_validate(doc)
    except ValidationError as exc:
        e = exc.errors()[0]
        raise BundleError(f"invalid bundle: {'.'.join(map(str, e['loc']))}: {e['msg']}") from exc


def import_bundle(
    session: Session, store: ArtifactStore, settings: Settings, bundle: _Bundle,
    written: list[str], *, project_slug: str | None = None, restrict_project_id: str | None = None,
) -> str:
    """Persist a validated bundle; ``written`` collects artifact keys (for cleanup on failure)."""
    slug = project_slug or bundle.project
    if restrict_project_id:
        project = session.get(Project, restrict_project_id)
        if project is None or project.slug != slug:
            raise BundleError("API key is not valid for this project")
    else:
        project = get_or_create_project(session, slug)
    if session.get(Trace, bundle.trace.id) is not None:
        raise BundleError(f"trace {bundle.trace.id} already exists")
    span_ids = {s.id for s in bundle.spans}
    if len(span_ids) != len(bundle.spans):
        raise BundleError("bundle contains duplicate span ids")
    clash = session.scalar(select(Span.id).where(Span.id.in_(span_ids)).limit(1))
    if clash:
        raise BundleError(f"span id {clash} already exists in another trace")

    red = redactor_from_settings(settings)

    def put(kind: str, span_id: str, value: Any) -> str:
        text = bounded_json(red.redact(value), settings.max_payload_bytes)
        try:
            key, sha, size = store.put(text.encode(), "application/json")
        except StorageError as exc:
            raise BundleError(str(exc)) from exc
        written.append(key)
        art = Artifact(trace_id=bundle.trace.id, span_id=span_id, kind=kind, storage_key=key,
                       mime_type="application/json", size_bytes=size, checksum=sha)
        session.add(art)
        session.flush()
        return art.id

    t = bundle.trace
    trace = Trace(id=t.id, project_id=project.id, name=t.name, status=t.status, started_at=t.started_at,
                  ended_at=t.ended_at, duration_ms=t.duration_ms, meta=red.redact(t.metadata), tags=t.tags)
    session.add(trace)
    session.flush()
    for s in bundle.spans:
        sp = Span(id=s.id, trace_id=t.id, parent_span_id=s.parent_span_id, name=s.name, span_type=s.span_type,
                  status=s.status, started_at=s.started_at, ended_at=s.ended_at, duration_ms=s.duration_ms,
                  attributes=red.redact(s.attributes))
        session.add(sp)
        session.flush()
        if s.input is not None:
            sp.input_reference = put("input", s.id, s.input)
        if s.output is not None:
            sp.output_reference = put("output", s.id, s.output)
        if s.error is not None:
            sp.error_reference = put("error", s.id, s.error)
            sp.error_type = str(s.error.get("type", ""))[:256] or None
            sp.error_message = str(s.error.get("message", ""))[:2000]
        for e in s.events:
            ts = e.get("timestamp")
            try:
                when = datetime.fromisoformat(ts) if isinstance(ts, str) else s.started_at
            except ValueError:
                when = s.started_at
            session.add(SpanEvent(trace_id=t.id, span_id=s.id, event_type=str(e.get("type", "event"))[:64],
                                  payload=red.redact(e.get("payload") if isinstance(e.get("payload"), dict) else {}),
                                  timestamp=when))
    session.flush()
    from tracenest.core.ingestion import _recompute_aggregates

    _recompute_aggregates(session, t.id)
    return t.id
