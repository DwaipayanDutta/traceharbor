from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from tracenest.api.dependencies import PrincipalDep, SessionDep, require
from tracenest.api.errors import ApiError
from tracenest.api.routes.ingest import read_limited
from tracenest.core import bundle as bundle_mod
from tracenest.core import compare as compare_mod
from tracenest.core import diagnostics as diag_mod
from tracenest.core import export_formats as export_mod
from tracenest.core import tracing
from tracenest.core.graph import build_graph, build_timeline
from tracenest.core.ingestion import get_or_create_project
from tracenest.schemas.api import TraceCreate
from tracenest.storage.models import Environment, Project, Span, SpanEvent, Trace, utcnow

router = APIRouter(prefix="/api/v1", tags=["traces"])


def _own_trace(session, principal, trace_id: str) -> Trace:  # type: ignore[no-untyped-def]
    t = tracing.get_trace(session, trace_id)
    vis = principal.visible_project_ids
    if t is None or (vis is not None and t.project_id not in vis):
        raise ApiError(404, "not_found", "Trace not found")  # 404 (not 403) avoids leaking existence
    return t


@router.get("/traces", dependencies=[require("read")])
def list_traces(
    session: SessionDep, principal: PrincipalDep,
    project: str | None = None, environment: str | None = None, status: str | None = Query(None, pattern="^(running|ok|error|cancelled)$"),
    q: str | None = Query(None, max_length=200), agent: str | None = None, model: str | None = None,
    tool: str | None = None, tag: str | None = None, has_error: bool | None = None,
    min_duration_ms: float | None = Query(None, ge=0), max_duration_ms: float | None = Query(None, ge=0),
    started_after: datetime | None = None, started_before: datetime | None = None,
    sort: str = Query("started_at", pattern="^(started_at|duration_ms|name|status|span_count|error_count|total_tokens)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
) -> dict:
    total, rows = tracing.list_traces(
        session, project_ids=principal.visible_project_ids, project_slug=project, environment=environment, status=status, q=q,
        agent=agent, model=model, tool=tool, tag=tag, has_error=has_error, min_duration_ms=min_duration_ms,
        max_duration_ms=max_duration_ms, started_after=started_after, started_before=started_before,
        sort=sort, order=order, limit=limit, offset=offset,
    )
    return {"total": total, "limit": limit, "offset": offset,
            "next_offset": offset + limit if offset + limit < total else None,
            "items": [tracing.trace_to_dict(t, slug, env) for t, slug, env in rows]}


@router.post("/traces", status_code=201, dependencies=[require("ingest")])
def create_trace(body: TraceCreate, session: SessionDep, principal: PrincipalDep, request: Request) -> dict:
    st = request.app.state
    if principal.admin:
        project = get_or_create_project(session, body.project)
    else:
        own = session.get(Project, principal.project_id)
        if own is None or own.slug != body.project:
            raise ApiError(403, "forbidden_project", "API key is not valid for this project")
        project = own
    import secrets
    tid = body.trace_id or secrets.token_hex(16)
    if session.get(Trace, tid):
        raise ApiError(409, "conflict", "Trace already exists")
    from tracenest.core.ingestion import redactor_from_settings
    red = redactor_from_settings(st.settings)
    t = Trace(id=tid, project_id=project.id, name=body.name, status="running",
              started_at=utcnow(),
              meta=red.redact(body.metadata), tags=body.tags)
    session.add(t)
    session.flush()
    return tracing.trace_to_dict(t, project.slug)


@router.get("/traces/compare", dependencies=[require("read")])
def compare_traces(
    session: SessionDep,
    principal: PrincipalDep,
    request: Request,
    a: str = Query(..., min_length=1, max_length=64),
    b: str = Query(..., min_length=1, max_length=64),
) -> dict:
    ta = _own_trace(session, principal, a)
    tb = _own_trace(session, principal, b)
    slug_a = session.scalar(select(Project.slug).where(Project.id == ta.project_id))
    slug_b = session.scalar(select(Project.slug).where(Project.id == tb.project_id))
    return compare_mod.compare_traces(
        session, request.app.state.artifacts, ta, tb, project_a=slug_a, project_b=slug_b
    )


@router.get("/traces/{trace_id}", dependencies=[require("read")])
def get_trace(trace_id: str, session: SessionDep, principal: PrincipalDep) -> dict:
    t = _own_trace(session, principal, trace_id)
    slug = session.scalar(select(Project.slug).where(Project.id == t.project_id))
    env = session.scalar(select(Environment.name).where(Environment.id == t.environment_id))
    return tracing.trace_to_dict(t, slug, env)


@router.delete("/traces/{trace_id}", status_code=204)
def delete_trace(trace_id: str, session: SessionDep, principal: PrincipalDep, request: Request) -> None:
    if not principal.admin:  # deletion is a local-admin operation; project API keys cannot delete
        raise ApiError(403, "forbidden", "Deleting traces requires local admin access")
    _own_trace(session, principal, trace_id)
    tracing.delete_traces(session, request.app.state.artifacts, [trace_id])


@router.get("/traces/{trace_id}/spans", dependencies=[require("read")])
def trace_spans(trace_id: str, session: SessionDep, principal: PrincipalDep,
                limit: int = Query(2000, ge=1, le=10000), offset: int = Query(0, ge=0)) -> dict:
    _own_trace(session, principal, trace_id)
    spans = tracing.list_spans(session, trace_id, limit, offset)
    return {"limit": limit, "offset": offset, "items": [tracing.span_to_dict(s) for s in spans]}


@router.get("/traces/{trace_id}/spans/{span_id}", dependencies=[require("read")])
def span_detail(trace_id: str, span_id: str, session: SessionDep, principal: PrincipalDep, request: Request) -> dict:
    _own_trace(session, principal, trace_id)
    sp = session.get(Span, span_id)
    if sp is None or sp.trace_id != trace_id:
        raise ApiError(404, "not_found", "Span not found")
    return tracing.span_detail(session, request.app.state.artifacts, sp)


@router.get("/traces/{trace_id}/graph", dependencies=[require("read")])
def trace_graph(trace_id: str, session: SessionDep, principal: PrincipalDep) -> dict:
    _own_trace(session, principal, trace_id)
    spans = tracing.list_spans(session, trace_id, limit=10000)
    links = session.scalars(select(SpanEvent).where(SpanEvent.trace_id == trace_id, SpanEvent.event_type == "link"))
    return build_graph(spans, links)


@router.get("/traces/{trace_id}/timeline", dependencies=[require("read")])
def trace_timeline(trace_id: str, session: SessionDep, principal: PrincipalDep) -> dict:
    t = _own_trace(session, principal, trace_id)
    spans = tracing.list_spans(session, trace_id, limit=10000)
    return {"trace_id": trace_id, "started_at": t.started_at, "duration_ms": t.duration_ms,
            "items": build_timeline(spans, t.started_at)}


@router.get("/traces/{trace_id}/diagnostics", dependencies=[require("read")])
def trace_diagnostics(trace_id: str, session: SessionDep, principal: PrincipalDep) -> dict:
    t = _own_trace(session, principal, trace_id)
    return diag_mod.analyze_trace(session, t)


@router.get("/traces/{trace_id}/export", dependencies=[require("read")])
def export_trace(
    trace_id: str,
    request: Request,
    principal: PrincipalDep,
    redact: bool = True,
    format: str = Query("json", pattern="^(json|markdown|pytest)$"),
) -> StreamingResponse:
    st = request.app.state

    def gen() -> Iterator[str]:
        with st.db.session() as s:
            t = _own_trace(s, principal, trace_id)
            slug = s.scalar(select(Project.slug).where(Project.id == t.project_id)) or "default"
            if format == "markdown":
                yield export_mod.export_markdown(s, st.artifacts, t, slug, st.settings, redact=redact)
            elif format == "pytest":
                yield export_mod.export_pytest(s, st.artifacts, t, slug, st.settings, redact=redact)
            else:
                yield from bundle_mod.export_bundle(s, st.artifacts, t, slug, st.settings, redact=redact)

    # Validate existence/ownership eagerly so errors are proper 404s, not broken streams.
    with st.db.session() as s:
        _own_trace(s, principal, trace_id)

    if format == "markdown":
        media, filename = "text/markdown; charset=utf-8", f"tracenest-{trace_id[:16]}.md"
    elif format == "pytest":
        media, filename = "text/x-python; charset=utf-8", f"test_trace_{trace_id[:16]}.py"
    else:
        media, filename = "application/json", f"tracenest-{trace_id[:16]}.json"

    return StreamingResponse(
        gen(),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/import", status_code=201, dependencies=[require("ingest")])
async def import_trace(request: Request, principal: PrincipalDep, project: str | None = None) -> dict:
    st = request.app.state
    raw = await read_limited(request, st.settings.max_request_bytes)

    def work() -> str:
        parsed = bundle_mod.parse_bundle(raw, st.settings.max_request_bytes)
        written: list[str] = []
        try:
            with st.db.session() as s:
                tid = bundle_mod.import_bundle(
                    s, st.artifacts, st.settings, parsed, written, project_slug=project,
                    restrict_project_id=None if principal.admin else principal.project_id)
            return tid
        except BaseException:
            for k in written:
                st.artifacts.delete(k)
            raise

    tid = await run_in_threadpool(work)
    st.bus.publish({"type": "traces.updated", "trace_ids": [tid]})
    return {"trace_id": tid}
