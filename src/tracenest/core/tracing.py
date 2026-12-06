"""Trace queries and mutations (framework independent)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import String, cast, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore, StorageError
from tracenest.storage.models import (
    Artifact,
    Environment,
    Project,
    ReplaySession,
    Span,
    SpanEvent,
    Trace,
)

log = logging.getLogger("tracenest.core")

SORTABLE = {
    "started_at": Trace.started_at, "duration_ms": Trace.duration_ms, "name": Trace.name,
    "status": Trace.status, "span_count": Trace.span_count, "error_count": Trace.error_count,
    "total_tokens": Trace.total_tokens,
}


def like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_traces(
    session: Session,
    *,
    project_ids: Sequence[str] | None = None,
    project_slug: str | None = None,
    environment: str | None = None,
    status: str | None = None,
    q: str | None = None,
    agent: str | None = None,
    model: str | None = None,
    tool: str | None = None,
    tag: str | None = None,
    has_error: bool | None = None,
    min_duration_ms: float | None = None,
    max_duration_ms: float | None = None,
    started_after: datetime | None = None,
    started_before: datetime | None = None,
    sort: str = "started_at",
    order: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[tuple[Trace, str, str | None]]]:
    stmt = (
        select(Trace, Project.slug, Environment.name)
        .join(Project, Project.id == Trace.project_id)
        .outerjoin(Environment, Environment.id == Trace.environment_id)
    )
    if project_ids is not None:
        stmt = stmt.where(Trace.project_id.in_(project_ids))
    if project_slug:
        stmt = stmt.where(Project.slug == project_slug)
    if environment:
        stmt = stmt.where(Environment.name == environment)
    if status:
        stmt = stmt.where(Trace.status == status)
    if q:
        pat = f"%{like_escape(q)}%"
        stmt = stmt.where(or_(Trace.name.ilike(pat, escape="\\"), Trace.id.ilike(pat, escape="\\")))
    if tag:
        stmt = stmt.where(cast(Trace.tags, String).like(f'%"{like_escape(tag)}"%', escape="\\"))
    if has_error is True:
        stmt = stmt.where(Trace.error_count > 0)
    elif has_error is False:
        stmt = stmt.where(Trace.error_count == 0)
    if min_duration_ms is not None:
        stmt = stmt.where(Trace.duration_ms >= min_duration_ms)
    if max_duration_ms is not None:
        stmt = stmt.where(Trace.duration_ms <= max_duration_ms)
    if started_after:
        stmt = stmt.where(Trace.started_at >= started_after)
    if started_before:
        stmt = stmt.where(Trace.started_at <= started_before)
    if agent:
        stmt = stmt.where(exists().where(Span.trace_id == Trace.id, Span.span_type == "agent", Span.name == agent))
    if model:
        stmt = stmt.where(exists().where(Span.trace_id == Trace.id, Span.attributes["llm.model"].as_string() == model))
    if tool:
        stmt = stmt.where(exists().where(Span.trace_id == Trace.id, Span.attributes["tool.name"].as_string() == tool))

    total = session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    col = SORTABLE.get(sort, Trace.started_at)
    stmt = stmt.order_by(col.asc() if order == "asc" else col.desc(), Trace.id)
    rows = session.execute(stmt.limit(limit).offset(offset)).all()
    return total, [(r[0], r[1], r[2]) for r in rows]


def trace_to_dict(t: Trace, project_slug: str | None = None, environment: str | None = None) -> dict[str, Any]:
    return {
        "id": t.id, "project_id": t.project_id, "project": project_slug, "environment": environment,
        "name": t.name, "status": t.status, "started_at": t.started_at, "ended_at": t.ended_at,
        "duration_ms": t.duration_ms, "metadata": t.meta or {}, "tags": t.tags or [],
        "span_count": t.span_count, "error_count": t.error_count, "total_tokens": t.total_tokens,
        "cost_usd": t.cost_usd, "created_at": t.created_at,
    }


def get_trace(session: Session, trace_id: str) -> Trace | None:
    return session.get(Trace, trace_id)


def list_spans(session: Session, trace_id: str, limit: int = 5000, offset: int = 0) -> list[Span]:
    return list(session.scalars(
        select(Span).where(Span.trace_id == trace_id).order_by(Span.started_at, Span.id).limit(limit).offset(offset)
    ))


def span_to_dict(sp: Span) -> dict[str, Any]:
    return {
        "id": sp.id, "trace_id": sp.trace_id, "parent_span_id": sp.parent_span_id, "name": sp.name,
        "span_type": sp.span_type, "status": sp.status, "started_at": sp.started_at, "ended_at": sp.ended_at,
        "duration_ms": sp.duration_ms, "attributes": sp.attributes or {}, "error_type": sp.error_type,
        "error_message": sp.error_message, "has_input": sp.input_reference is not None,
        "has_output": sp.output_reference is not None,
    }


def read_artifact(session: Session, store: ArtifactStore, artifact_id: str | None) -> Any:
    if not artifact_id:
        return None
    art = session.get(Artifact, artifact_id)
    if art is None:
        return {"_unavailable": "artifact record missing"}
    try:
        return json.loads(store.get(art.storage_key, art.checksum))
    except (StorageError, ValueError) as exc:
        return {"_unavailable": str(exc)}


def span_detail(session: Session, store: ArtifactStore, sp: Span) -> dict[str, Any]:
    events = session.scalars(
        select(SpanEvent).where(SpanEvent.span_id == sp.id, SpanEvent.trace_id == sp.trace_id).order_by(SpanEvent.id)
    )
    d = span_to_dict(sp)
    d.update(
        input=read_artifact(session, store, sp.input_reference),
        output=read_artifact(session, store, sp.output_reference),
        error=read_artifact(session, store, sp.error_reference),
        events=[{"type": e.event_type, "payload": e.payload, "timestamp": e.timestamp} for e in events],
    )
    return d


def _chunks(items: Sequence[str], size: int = 400) -> Iterator[Sequence[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _branch_traces_of(session: Session, trace_ids: Sequence[str]) -> list[str]:
    """Return trace IDs created by branch replays of trace_ids (transitively)."""
    seen = set(trace_ids)
    found: list[str] = []
    frontier = sorted(seen)
    while frontier:
        nxt: list[str] = []
        for chunk in _chunks(frontier):
            rows = session.scalars(
                select(ReplaySession.replay_trace_id).where(
                    ReplaySession.source_trace_id.in_(chunk),
                    ReplaySession.replay_trace_id.is_not(None),
                )
            )
            for tid in rows:
                if tid and tid not in seen:
                    seen.add(tid)
                    found.append(tid)
                    nxt.append(tid)
        frontier = nxt
    return found


def _preserve_branch_artifacts(session: Session, store: ArtifactStore, trace_ids: Sequence[str]) -> None:
    """Transfer artifact ownership from doomed traces to their branch traces."""
    doomed = set(trace_ids)
    inherited: dict[str, Artifact] = {}
    for tid in _branch_traces_of(session, trace_ids):
        spans = list(session.scalars(select(Span).where(Span.trace_id == tid)))
        refs = sorted({r for sp in spans
                       for r in (sp.input_reference, sp.output_reference, sp.error_reference) if r})
        shared: dict[str, Artifact] = {a: inherited[a] for a in refs if a in inherited}
        for chunk in _chunks(refs):
            for art in session.scalars(
                select(Artifact).where(Artifact.id.in_(chunk), Artifact.trace_id.in_(doomed))
            ):
                shared[art.id] = art
        remap: dict[str, str] = {}
        for aid, art in shared.items():
            if aid not in inherited:
                art.trace_id = tid  # first branch inherits the row
                inherited[aid] = art
                continue
            try:  # second+ branch gets a file copy
                key, checksum, size = store.put(store.get(art.storage_key, art.checksum), art.mime_type)
            except StorageError as exc:
                log.warning("could not preserve artifact for branch trace",
                            extra={"trace_id": tid, "error": str(exc)})
                continue
            copy = Artifact(trace_id=tid, span_id=art.span_id, kind=art.kind,
                            storage_key=key, mime_type=art.mime_type, size_bytes=size, checksum=checksum)
            session.add(copy)
            session.flush()
            remap[aid] = copy.id
        if remap:
            for sp in spans:
                sp.input_reference = remap.get(sp.input_reference or "", sp.input_reference)
                sp.output_reference = remap.get(sp.output_reference or "", sp.output_reference)
                sp.error_reference = remap.get(sp.error_reference or "", sp.error_reference)
    session.flush()


def delete_traces(session: Session, store: ArtifactStore, trace_ids: Sequence[str]) -> int:
    """Delete traces (DB cascade) and their artifact files. Returns deleted trace count."""
    if not trace_ids:
        return 0
    _preserve_branch_artifacts(session, store, trace_ids)
    keys = list(session.scalars(select(Artifact.storage_key).where(Artifact.trace_id.in_(trace_ids))))
    res = session.execute(delete(Trace).where(Trace.id.in_(trace_ids)))
    session.flush()
    session.commit()  # make the DB change durable before removing files
    for k in keys:
        store.delete(k)
    return int(getattr(res, "rowcount", 0) or 0)


def prune_older_than(session: Session, store: ArtifactStore, days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    ids = list(session.scalars(select(Trace.id).where(Trace.started_at < cutoff)))
    total = 0
    for i in range(0, len(ids), 200):
        total += delete_traces(session, store, ids[i : i + 200])
    return total


def overview_counts(session: Session, project_ids: Sequence[str] | None = None) -> dict[str, Any]:
    stmt = select(Trace.status, func.count()).group_by(Trace.status)
    if project_ids is not None:
        stmt = stmt.where(Trace.project_id.in_(project_ids))
    return {status: n for status, n in session.execute(stmt)}
