"""Event ingestion: validation, idempotency, normalisation and persistence.

Independent of FastAPI. Handles out-of-order delivery (``span.end`` before
``span.start``), duplicate delivery (idempotent by ``event_id``) and keeps
per-trace aggregates up to date.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore, StorageError
from tracenest.config import Settings
from tracenest.core.serialization import bounded_json
from tracenest.schemas.events import DATA_MODELS, Event, IngestRequest, RejectedEvent
from tracenest.sdk.redaction import Redactor
from tracenest.storage.database import Database
from tracenest.storage.models import (
    Artifact,
    Environment,
    IngestedEvent,
    Project,
    Span,
    SpanEvent,
    Trace,
    new_id,
)


class IngestError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class IngestResult:
    accepted: int = 0
    duplicates: int = 0
    rejected: list[RejectedEvent] = field(default_factory=list)
    touched_traces: set[str] = field(default_factory=set)
    project_id: str | None = None


def redactor_from_settings(settings: Settings) -> Redactor:
    r = settings.redaction
    return Redactor(enabled=r.enabled, keys=r.keys, patterns=r.patterns, detect_secrets=r.detect_secrets)


def get_or_create_project(session: Session, slug: str, name: str | None = None) -> Project:
    project = session.scalar(select(Project).where(Project.slug == slug))
    if project is None:
        project = Project(slug=slug, name=name or slug)
        session.add(project)
        session.flush()
    return project


class IngestionService:
    def __init__(self, db: Database, artifacts: ArtifactStore, settings: Settings) -> None:
        self.db = db
        self.artifacts = artifacts
        self.settings = settings  # replaced in-place by PATCH /settings (same object mutated)

    def ingest(
        self,
        req: IngestRequest,
        *,
        restrict_project_id: str | None = None,
        auto_create_project: bool = True,
    ) -> IngestResult:
        written: list[str] = []
        try:
            with self.db.session() as session:
                result = self._ingest(session, req, restrict_project_id, auto_create_project, written)
            return result
        except BaseException:
            for key in written:  # no orphan files when the transaction rolls back
                self.artifacts.delete(key)
            raise

    # ------------------------------------------------------------------ core
    def _ingest(
        self,
        session: Session,
        req: IngestRequest,
        restrict_project_id: str | None,
        auto_create: bool,
        written: list[str],
    ) -> IngestResult:
        result = IngestResult()
        if restrict_project_id:
            project = session.get(Project, restrict_project_id)
            if project is None or project.slug != req.project:
                raise IngestError("forbidden_project", "API key is not valid for this project", 403)
        elif auto_create:
            project = get_or_create_project(session, req.project)
        else:
            project = session.scalar(select(Project).where(Project.slug == req.project))
            if project is None:
                raise IngestError("project_not_found", f"Project '{req.project}' does not exist", 404)
        result.project_id = project.id

        env_id: str | None = None
        if req.environment:
            env = session.scalar(
                select(Environment).where(Environment.project_id == project.id, Environment.name == req.environment)
            )
            if env is None:
                env = Environment(project_id=project.id, name=req.environment)
                session.add(env)
                session.flush()
            env_id = env.id

        ids = [e.event_id for e in req.events]
        seen: set[str] = set(session.scalars(select(IngestedEvent.event_id).where(IngestedEvent.event_id.in_(ids))))
        redactor = redactor_from_settings(self.settings)
        ctx = _Ctx(session, project, env_id, redactor, self, written)
        ctx.preload(req.events)

        for ev in sorted(req.events, key=lambda e: e.timestamp):
            if ev.event_id in seen:
                result.duplicates += 1
                continue
            try:
                ctx.apply(ev)
            except _Reject as rej:
                result.rejected.append(RejectedEvent(event_id=ev.event_id, reason=str(rej)))
                continue
            seen.add(ev.event_id)
            session.add(IngestedEvent(event_id=ev.event_id, trace_id=ev.trace_id))
            result.accepted += 1
            result.touched_traces.add(ev.trace_id)

        session.flush()
        for trace_id in result.touched_traces:
            _recompute_aggregates(session, trace_id)
        return result


class _Reject(Exception):
    pass


class _Ctx:
    def __init__(self, session: Session, project: Project, env_id: str | None, red: Redactor,
                 svc: IngestionService, written: list[str]) -> None:
        self.s, self.project, self.env_id, self.red, self.svc, self.written = session, project, env_id, red, svc, written
        self.traces: dict[str, Trace] = {}
        self.spans: dict[str, Span] = {}

    def preload(self, events: list[Event]) -> None:
        tids = {e.trace_id for e in events}
        sids = {e.span_id for e in events if e.span_id}
        for t in self.s.scalars(select(Trace).where(Trace.id.in_(tids))):
            self.traces[t.id] = t
        if sids:
            for sp in self.s.scalars(select(Span).where(Span.id.in_(sids))):
                self.spans[sp.id] = sp

    # -- helpers
    def trace(self, ev: Event) -> Trace:
        t = self.traces.get(ev.trace_id)
        if t is None:
            t = Trace(
                id=ev.trace_id, project_id=self.project.id, environment_id=self.env_id,
                name="(unnamed)", status="running", started_at=ev.timestamp, meta={}, tags=[],
            )
            self.s.add(t)
            self.s.flush()
            self.traces[t.id] = t
        elif t.project_id != self.project.id:
            raise _Reject("trace belongs to a different project")
        return t

    def span(self, ev: Event) -> Span:
        if not ev.span_id:
            raise _Reject(f"{ev.type} requires span_id")
        sp = self.spans.get(ev.span_id)
        if sp is None:
            sp = Span(id=ev.span_id, trace_id=ev.trace_id, name="(unknown)", span_type="custom",
                      status="running", started_at=ev.timestamp, attributes={})
            self.s.add(sp)
            self.s.flush()
            self.spans[sp.id] = sp
        elif sp.trace_id != ev.trace_id:
            raise _Reject("span id already used by a different trace")
        return sp

    def payload(self, trace_id: str, span_id: str, kind: str, value: Any) -> str:
        text = bounded_json(self.red.redact(value), self.svc.settings.max_payload_bytes)
        try:
            key, sha, size = self.svc.artifacts.put(text.encode("utf-8"), "application/json")
        except StorageError as exc:
            raise IngestError("storage_error", str(exc), 507) from exc
        self.written.append(key)
        art = Artifact(trace_id=trace_id, span_id=span_id, kind=kind, storage_key=key,
                       mime_type="application/json", size_bytes=size, checksum=sha)
        self.s.add(art)
        self.s.flush()
        return art.id

    # -- dispatch
    def apply(self, ev: Event) -> None:
        model = DATA_MODELS[ev.type]
        try:
            data = model.model_validate(ev.data)
        except ValidationError as exc:
            first = exc.errors()[0]
            raise _Reject(f"invalid {ev.type} data: {'.'.join(map(str, first['loc']))}: {first['msg']}") from exc
        raw = ev.data
        getattr(self, "_" + ev.type.replace(".", "_"))(ev, data, raw)

    def _trace_start(self, ev: Event, data: Any, raw: dict[str, Any]) -> None:
        t = self.trace(ev)
        t.name = data.name
        t.started_at = min(t.started_at, ev.timestamp)
        t.meta = {**(t.meta or {}), **self.red.redact(data.metadata)}
        t.tags = sorted({*(t.tags or []), *data.tags})
        if self.env_id and not t.environment_id:
            t.environment_id = self.env_id

    def _trace_end(self, ev: Event, data: Any, raw: dict[str, Any]) -> None:
        t = self.trace(ev)
        t.status = data.status
        t.ended_at = ev.timestamp
        t.duration_ms = data.duration_ms if data.duration_ms is not None else _ms(t.started_at, ev.timestamp)

    def _span_start(self, ev: Event, data: Any, raw: dict[str, Any]) -> None:
        self.trace(ev)
        sp = self.span(ev)
        sp.name, sp.span_type = data.name, data.span_type
        sp.parent_span_id = data.parent_span_id
        sp.started_at = ev.timestamp
        sp.attributes = {**(sp.attributes or {}), **self.red.redact(data.attributes)}
        if "input" in raw and not sp.input_reference:
            sp.input_reference = self.payload(ev.trace_id, sp.id, "input", raw["input"])
        if sp.ended_at and sp.duration_ms is None:
            sp.duration_ms = _ms(sp.started_at, sp.ended_at)

    def _span_end(self, ev: Event, data: Any, raw: dict[str, Any]) -> None:
        t = self.trace(ev)
        sp = self.span(ev)
        sp.status = data.status
        sp.ended_at = ev.timestamp
        sp.duration_ms = data.duration_ms if data.duration_ms is not None else _ms(sp.started_at, ev.timestamp)
        if sp.name == "(unknown)" and data.duration_ms is not None:  # end arrived first
            sp.started_at = ev.timestamp - timedelta(milliseconds=data.duration_ms)
        sp.attributes = {**(sp.attributes or {}), **self.red.redact(data.attributes)}
        if "input" in raw and not sp.input_reference:
            sp.input_reference = self.payload(ev.trace_id, sp.id, "input", raw["input"])
        if "output" in raw:
            sp.output_reference = self.payload(ev.trace_id, sp.id, "output", raw["output"])
        if data.error is not None:
            err = json.loads(data.error.model_dump_json())
            err["message"] = self.red.redact_str(err.get("message") or "")
            if err.get("stacktrace"):
                err["stacktrace"] = self.red.redact_str(err["stacktrace"])
            sp.error_reference = self.payload(ev.trace_id, sp.id, "error", err)
            sp.error_type = err.get("type")
            sp.error_message = (err.get("message") or "")[:2000]
        for link in data.links:
            self.s.add(SpanEvent(trace_id=t.id, span_id=sp.id, event_type="link",
                                 payload=self.red.redact(link), timestamp=ev.timestamp))

    def _span_event(self, ev: Event, data: Any, raw: dict[str, Any]) -> None:
        self.trace(ev)
        sp = self.span(ev)
        self.s.add(SpanEvent(trace_id=ev.trace_id, span_id=sp.id, event_type=data.name,
                             payload=self.red.redact(data.payload), timestamp=ev.timestamp))


def _ms(a: datetime, b: datetime) -> float:
    return max(0.0, round((b - a).total_seconds() * 1000, 3))


def _recompute_aggregates(session: Session, trace_id: str) -> None:
    tokens = Span.attributes["llm.usage.total_tokens"].as_float()
    cost = Span.attributes["cost.estimated_usd"].as_float()
    row = session.execute(
        select(
            func.count(Span.id),
            func.coalesce(func.sum(case((Span.status == "error", 1), else_=0)), 0),
            func.sum(tokens),
            func.sum(cost),
        ).where(Span.trace_id == trace_id)
    ).one()
    t = session.get(Trace, trace_id)
    if t is not None:
        t.span_count, t.error_count = int(row[0]), int(row[1])
        t.total_tokens = int(row[2]) if row[2] is not None else None
        t.cost_usd = float(row[3]) if row[3] is not None else None


__all__ = ["IngestError", "IngestResult", "IngestionService", "new_id", "get_or_create_project"]
