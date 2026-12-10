"""Replay engine: safe reconstruction of persisted trace/span events.

Modes
-----
playback
    Read stored spans and artifacts; reconstruct the chronological execution
    timeline.  No application code is executed.  No external calls.

branch
    Apply span-level input/output/response overrides; create a new branch
    trace record (source trace is NEVER modified).

deterministic
    Re-running instrumented Python code against recorded fixtures.  This mode
    requires explicit fixture configuration and an external-execution permission
    flag.  It is blocked by default and raises an explicit error.

Safety rules (enforced server-side)
------------------------------------
* No external HTTP/TCP calls are made during replay.
* No serialised Python objects are executed or unpickled.
* The source trace and its spans are never modified.
* Artifact writes are limited to new branch-trace artifacts.
* The ``external_execution`` permission must be explicitly set to True in the
  replay configuration before deterministic mode is attempted (future phase).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore
from tracenest.core.compare import unified_json_diff
from tracenest.core.tracing import read_artifact, span_to_dict
from tracenest.storage.models import Artifact, ReplaySession, Span, Trace, new_id, utcnow

# Span types that commonly have external side effects in the original trace.
_EXTERNAL_TYPES = frozenset({"tool", "http", "webhook", "email", "deploy", "payment", "db"})

SAFETY_NOTICE = (
    "RECONSTRUCTED PLAYBACK — This is a read-only reconstruction of persisted "
    "trace events. No application code was executed. No external services were "
    "called. Inputs, outputs, and durations are taken from recorded storage."
)
BRANCH_NOTICE = (
    "BRANCH REPLAY — Span overrides were applied to create a new branch trace. "
    "The source trace is unchanged. No external services were called. "
    "Durations and statuses reflect the original execution unless explicitly overridden."
)


def _load_spans_with_artifacts(
    session: Session, store: ArtifactStore, trace_id: str
) -> list[dict[str, Any]]:
    spans = list(session.scalars(
        select(Span).where(Span.trace_id == trace_id).order_by(Span.started_at, Span.id)
    ))
    result = []
    for sp in spans:
        d = span_to_dict(sp)
        d["input"] = read_artifact(session, store, sp.input_reference)
        d["output"] = read_artifact(session, store, sp.output_reference)
        d["error_detail"] = read_artifact(session, store, sp.error_reference)
        d["input_reference"] = sp.input_reference
        d["output_reference"] = sp.output_reference
        d["error_reference"] = sp.error_reference
        result.append(d)
    return result


def _preview(value: Any, max_chars: int = 400) -> Any:
    if value is None:
        return None
    try:
        s = json.dumps(value, default=str)
    except (TypeError, ValueError):
        s = str(value)
    return s[:max_chars] + ("…" if len(s) > max_chars else "")


def _ms_offset(dt: datetime | None, t0_ms: float) -> float | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp() * 1000.0 - t0_ms


def run_playback(session: Session, store: ArtifactStore, replay: ReplaySession) -> None:
    """Reconstruct the execution timeline from persisted events (read-only)."""
    trace = session.get(Trace, replay.source_trace_id)
    if trace is None:
        replay.status = "failed"
        replay.error_message = "Source trace not found"
        replay.completed_at = utcnow()
        return

    spans = _load_spans_with_artifacts(session, store, replay.source_trace_id)
    t0 = trace.started_at
    if t0.tzinfo is None:
        t0 = t0.replace(tzinfo=UTC)
    t0_ms = t0.timestamp() * 1000.0

    external_types: set[str] = set()
    timeline = []
    for s in spans:
        if s["span_type"] in _EXTERNAL_TYPES:
            external_types.add(s["span_type"])
        timeline.append({
            "span_id": s["id"],
            "name": s["name"],
            "span_type": s["span_type"],
            "status": s["status"],
            "parent_span_id": s["parent_span_id"],
            "started_at": s["started_at"].isoformat() if s["started_at"] else None,
            "ended_at": s["ended_at"].isoformat() if s["ended_at"] else None,
            "offset_ms": _ms_offset(s["started_at"], t0_ms),
            "duration_ms": s["duration_ms"],
            "attributes": s["attributes"],
            "input_preview": _preview(s["input"]),
            "output_preview": _preview(s["output"]),
            "error_type": s["error_type"],
            "error_message": s["error_message"],
            "has_artifacts": {
                "input": s["input_reference"] is not None,
                "output": s["output_reference"] is not None,
                "error": s["error_reference"] is not None,
            },
            "external": s["span_type"] in _EXTERNAL_TYPES,
        })

    warnings = []
    if external_types:
        warnings.append(
            f"{sum(1 for s in timeline if s['external'])} span(s) with potential "
            f"external side effects ({', '.join(sorted(external_types))}) were NOT "
            "re-executed — displayed as recorded."
        )

    replay.result = {
        "safety_notice": SAFETY_NOTICE,
        "warnings": warnings,
        "source_trace": {
            "id": trace.id,
            "name": trace.name,
            "status": trace.status,
            "started_at": trace.started_at.isoformat(),
            "ended_at": trace.ended_at.isoformat() if trace.ended_at else None,
            "duration_ms": trace.duration_ms,
        },
        "timeline": timeline,
        "span_count": len(spans),
        "provenance": {
            "source_trace_id": trace.id,
            "spans_read": len(spans),
            "artifacts_read": sum(
                1 for s in spans
                if s["input_reference"] or s["output_reference"] or s["error_reference"]
            ),
        },
    }
    replay.status = "completed"
    replay.completed_at = utcnow()


def run_branch(
    session: Session,
    store: ArtifactStore,
    replay: ReplaySession,
    overrides: list[dict[str, Any]],
) -> None:
    """Apply span-level overrides and create a branch trace.

    override schema: {"span_id": str, "override_type": str, "value": Any}
    override_type values: "input" | "output" | "tool_response" | "model_response"
    """
    trace = session.get(Trace, replay.source_trace_id)
    if trace is None:
        replay.status = "failed"
        replay.error_message = "Source trace not found"
        replay.completed_at = utcnow()
        return

    # Build override map, validate structure
    override_map: dict[str, dict[str, Any]] = {}
    for item in overrides:
        sid = item.get("span_id")
        if not sid or not isinstance(sid, str):
            replay.status = "failed"
            replay.error_message = f"Override missing or invalid span_id: {item!r}"
            replay.completed_at = utcnow()
            return
        ot = item.get("override_type", "")
        if ot not in ("input", "output", "tool_response", "model_response"):
            replay.status = "failed"
            replay.error_message = (
                f"Unknown override_type {ot!r} for span {sid!r}. "
                "Allowed: input, output, tool_response, model_response"
            )
            replay.completed_at = utcnow()
            return
        override_map[sid] = item

    source_spans = list(session.scalars(
        select(Span).where(Span.trace_id == replay.source_trace_id).order_by(Span.started_at, Span.id)
    ))

    # Fail fast for unknown span ids
    span_id_set = {sp.id for sp in source_spans}
    unknown = set(override_map) - span_id_set
    if unknown:
        replay.status = "failed"
        replay.error_message = (
            f"Overrides reference span IDs not found in source trace: {sorted(unknown)}"
        )
        replay.completed_at = utcnow()
        return

    # Create branch trace (never modifies source)
    branch_id = new_id()
    branch_trace = Trace(
        id=branch_id,
        project_id=trace.project_id,
        environment_id=trace.environment_id,
        name=f"[Branch] {trace.name}",
        status=trace.status,
        started_at=trace.started_at,
        ended_at=trace.ended_at,
        duration_ms=trace.duration_ms,
        meta={
            **(trace.meta or {}),
            "replay_source_trace_id": trace.id,
            "replay_session_id": replay.id,
            "replay_mode": "branch",
            "replay_label": "BRANCH REPLAY",
        },
        tags=list(trace.tags or []),
        span_count=trace.span_count,
        error_count=trace.error_count,
        total_tokens=trace.total_tokens,
        cost_usd=trace.cost_usd,
    )
    session.add(branch_trace)
    session.flush()  # assign branch_id before adding artifacts

    diff: list[dict[str, Any]] = []
    overrides_applied = 0
    id_map: dict[str, str] = {sp.id: new_id() for sp in source_spans}

    for sp in source_spans:
        branch_span_id = id_map[sp.id]
        ov: dict[str, Any] | None = override_map.get(sp.id)
        new_input_ref = sp.input_reference
        new_output_ref = sp.output_reference
        input_changed = False
        output_changed = False

        if ov:
            encoded = json.dumps(ov.get("value"), default=str).encode()
            ov_type = ov["override_type"]

            if ov_type == "input":
                key, chk, size = store.put(encoded)
                art = Artifact(
                    trace_id=branch_id, span_id=branch_span_id, kind="input",
                    storage_key=key, mime_type="application/json",
                    size_bytes=size, checksum=chk,
                )
                session.add(art)
                session.flush()
                new_input_ref = art.id
                input_changed = True
                overrides_applied += 1
            else:  # output | tool_response | model_response
                key, chk, size = store.put(encoded)
                art = Artifact(
                    trace_id=branch_id, span_id=branch_span_id, kind="output",
                    storage_key=key, mime_type="application/json",
                    size_bytes=size, checksum=chk,
                )
                session.add(art)
                session.flush()
                new_output_ref = art.id
                output_changed = True
                overrides_applied += 1

        # Create a copy of the span in the branch trace with remapped parent IDs
        mapped_parent = id_map.get(sp.parent_span_id, sp.parent_span_id) if sp.parent_span_id else None
        branch_span = Span(
            id=branch_span_id,
            trace_id=branch_id,
            parent_span_id=mapped_parent,
            name=sp.name,
            span_type=sp.span_type,
            status=sp.status,
            started_at=sp.started_at,
            ended_at=sp.ended_at,
            duration_ms=sp.duration_ms,
            attributes={
                **(sp.attributes or {}),
                "replay.source_span_id": sp.id,
                "replay.source_trace_id": trace.id,
            },
            input_reference=new_input_ref,
            output_reference=new_output_ref,
            error_reference=sp.error_reference,
            error_type=sp.error_type,
            error_message=sp.error_message,
        )
        session.add(branch_span)

        orig_out = read_artifact(session, store, sp.output_reference)
        orig_inp = read_artifact(session, store, sp.input_reference)
        new_out = ov.get("value") if (ov and output_changed) else orig_out
        new_inp = ov.get("value") if (ov and input_changed) else orig_inp
        diff.append({
            "source_span_id": sp.id,
            "branch_span_id": branch_span_id,
            "name": sp.name,
            "span_type": sp.span_type,
            "orig_status": sp.status,
            "orig_duration_ms": sp.duration_ms,
            "orig_error_type": sp.error_type,
            "branch_status": sp.status,
            "branch_duration_ms": sp.duration_ms,
            "branch_error_type": sp.error_type,
            "input_changed": input_changed,
            "output_changed": output_changed,
            "override_applied": bool(ov),
            "orig_output": orig_out,
            "branch_output": new_out,
            "orig_input": orig_inp,
            "branch_input": new_inp,
            "output_diff": unified_json_diff(orig_out, new_out, "orig", "branch") if output_changed else [],
            "input_diff": unified_json_diff(orig_inp, new_inp, "orig", "branch") if input_changed else [],
        })

    replay.replay_trace_id = branch_id
    replay.result = {
        "safety_notice": BRANCH_NOTICE,
        "warnings": [],
        "source_trace": {
            "id": trace.id, "name": trace.name, "status": trace.status,
            "started_at": trace.started_at.isoformat(),
        },
        "branch_trace": {
            "id": branch_id, "name": branch_trace.name,
        },
        "overrides_applied": overrides_applied,
        "diff": diff,
        "span_count": len(source_spans),
        "provenance": {
            "source_trace_id": trace.id,
            "spans_copied": len(source_spans),
            "overrides_applied": overrides_applied,
        },
    }
    replay.status = "completed"
    replay.completed_at = utcnow()


def run_replay(
    session: Session,
    store: ArtifactStore,
    replay: ReplaySession,
    overrides: list[dict[str, Any]],
) -> None:
    """Dispatch to the appropriate replay mode handler."""
    if replay.mode == "deterministic":
        replay.status = "failed"
        replay.error_message = (
            "Deterministic re-execution requires explicit fixture configuration "
            "and 'external_execution: true' in the replay configuration. "
            "This mode is not yet available. "
            "Use mode='playback' for read-only reconstruction, or mode='branch' "
            "for fixture-based override replay without code execution."
        )
        replay.completed_at = utcnow()
        return

    if replay.mode == "playback":
        run_playback(session, store, replay)
    elif replay.mode == "branch":
        run_branch(session, store, replay, overrides)
    else:
        replay.status = "failed"
        replay.error_message = f"Unknown replay mode: {replay.mode!r}"
        replay.completed_at = utcnow()
