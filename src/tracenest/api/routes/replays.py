"""Replay API — POST/GET /api/v1/replays, diff and cancel sub-resources."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from tracenest.api.dependencies import PrincipalDep, SessionDep, require
from tracenest.api.errors import ApiError
from tracenest.artifacts.store import ArtifactStore
from tracenest.core import replay as replay_engine
from tracenest.core.compare import unified_json_diff
from tracenest.core.tracing import read_artifact
from tracenest.schemas.api import ReplayCreate, ReplayDiff, ReplayOut, SpanDiff
from tracenest.storage.models import ReplaySession, Span, Trace, utcnow

router = APIRouter(prefix="/api/v1/replays", tags=["replay"])


def _store_dep(request: Request) -> ArtifactStore:
    return request.app.state.artifacts  # type: ignore[no-any-return]


StoreDep = Annotated[ArtifactStore, Depends(_store_dep)]


def _own_replay(session: SessionDep, principal: PrincipalDep, replay_id: str) -> ReplaySession:
    replay = session.get(ReplaySession, replay_id)
    if replay is None:
        raise ApiError(404, "not_found", "Replay session not found")
    trace = session.get(Trace, replay.source_trace_id)
    vis = principal.visible_project_ids
    if trace is None or (vis is not None and trace.project_id not in vis):
        raise ApiError(404, "not_found", "Replay session not found")
    return replay


@router.post("", status_code=201, dependencies=[require("read")])
def create_replay(
    body: ReplayCreate,
    session: SessionDep,
    principal: PrincipalDep,
    store: StoreDep,
) -> ReplayOut:
    """Create and immediately execute a replay session.

    - **playback**: read-only reconstruction of the execution timeline from persisted events.
    - **branch**: apply span-level overrides and create a new branch trace.
    - **deterministic**: blocked by default — requires explicit fixture configuration.
    """
    source = session.get(Trace, body.source_trace_id)
    vis = principal.visible_project_ids
    if source is None or (vis is not None and source.project_id not in vis):
        raise ApiError(404, "not_found", "Source trace not found")

    if body.configuration.get("external_execution") and not principal.admin:
        raise ApiError(403, "forbidden", "external_execution requires admin privileges")
    if body.mode == "branch" and not body.overrides:
        raise ApiError(422, "validation_error", "Branch replay requires at least one override")

    replay = ReplaySession(
        source_trace_id=body.source_trace_id,
        mode=body.mode,
        status="running",
        configuration=body.configuration,
    )
    session.add(replay)
    session.flush()

    overrides = [ov.model_dump() for ov in body.overrides]
    replay_engine.run_replay(session, store, replay, overrides)
    session.commit()

    return ReplayOut.model_validate(replay)


@router.get("", dependencies=[require("read")])
def list_replays(
    session: SessionDep,
    principal: PrincipalDep,
    source_trace_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """List replay sessions visible to the caller."""
    vis = principal.visible_project_ids

    base = select(ReplaySession).join(Trace, Trace.id == ReplaySession.source_trace_id)
    if vis is not None:
        base = base.where(Trace.project_id.in_(vis))
    if source_trace_id:
        base = base.where(ReplaySession.source_trace_id == source_trace_id)

    total = session.scalar(
        select(func.count()).select_from(base.order_by(None).subquery())
    ) or 0

    items = list(session.scalars(
        base.order_by(ReplaySession.created_at.desc()).limit(limit).offset(offset)
    ))
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [ReplayOut.model_validate(r) for r in items],
    }


@router.get("/{replay_id}", dependencies=[require("read")])
def get_replay(
    replay_id: str,
    session: SessionDep,
    principal: PrincipalDep,
) -> ReplayOut:
    """Get a replay session with its full result."""
    return ReplayOut.model_validate(_own_replay(session, principal, replay_id))


@router.get("/{replay_id}/diff", dependencies=[require("read")])
def get_diff(
    replay_id: str,
    session: SessionDep,
    principal: PrincipalDep,
    store: StoreDep,
) -> ReplayDiff:
    """Get span-level diff for a completed branch replay."""
    replay = _own_replay(session, principal, replay_id)
    if replay.mode != "branch":
        raise ApiError(422, "validation_error", "Diffs are only available for branch replays")
    if replay.status != "completed":
        raise ApiError(409, "conflict", f"Replay is {replay.status!r}, not completed")

    raw_diff = (replay.result or {}).get("diff", [])
    spans: list[SpanDiff] = []
    for entry in raw_diff:
        enriched = dict(entry)
        if entry.get("input_changed") or entry.get("output_changed"):
            src_sp = session.get(Span, entry["source_span_id"])
            br_sp = session.get(Span, entry["branch_span_id"])
            if entry.get("input_changed") and src_sp and br_sp:
                oi = read_artifact(session, store, src_sp.input_reference)
                bi = read_artifact(session, store, br_sp.input_reference)
                enriched["orig_input"] = oi
                enriched["branch_input"] = bi
                enriched["input_diff"] = unified_json_diff(oi, bi, "source.input", "branch.input")
            if entry.get("output_changed") and src_sp and br_sp:
                oo = read_artifact(session, store, src_sp.output_reference)
                bo = read_artifact(session, store, br_sp.output_reference)
                enriched["orig_output"] = oo
                enriched["branch_output"] = bo
                enriched["output_diff"] = unified_json_diff(oo, bo, "source.output", "branch.output")
        spans.append(SpanDiff(**enriched))
    return ReplayDiff(
        replay_id=replay.id,
        source_trace_id=replay.source_trace_id,
        mode=replay.mode,
        replay_trace_id=replay.replay_trace_id,
        spans=spans,
    )


@router.post("/{replay_id}/cancel", dependencies=[require("read")])
def cancel_replay(
    replay_id: str,
    session: SessionDep,
    principal: PrincipalDep,
) -> ReplayOut:
    """Cancel a pending or running replay session."""
    replay = _own_replay(session, principal, replay_id)
    if replay.status not in ("pending", "running"):
        raise ApiError(409, "conflict", f"Cannot cancel a replay in status {replay.status!r}")
    replay.status = "cancelled"
    replay.completed_at = utcnow()
    session.commit()
    return ReplayOut.model_validate(replay)
