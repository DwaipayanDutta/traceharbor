"""Automatic trace diagnostics: time breakdown, bottlenecks, failure origin, and loop detection."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest.core import tracing
from tracenest.storage.models import Artifact, Span, Trace

_LLM_TYPES = frozenset({"llm", "model", "chat", "completion"})
_TOOL_TYPES = frozenset({"tool", "tool_call"})
_RETRIEVER_TYPES = frozenset({"retriever", "retrieval"})
_STALE_RUNNING_AGE = timedelta(hours=1)


def _category(sp: Span) -> str:
    attrs = sp.attributes or {}
    st = (sp.span_type or "").lower()
    if st in _LLM_TYPES or "llm.model" in attrs:
        return "llm"
    if st in _TOOL_TYPES or "tool.name" in attrs:
        return "tool"
    if st in _RETRIEVER_TYPES:
        return "retriever"
    return "other"


def analyze_trace(
    session: Session,
    trace: Trace,
    spans: Sequence[Span] | None = None,
) -> dict[str, Any]:
    """Compute diagnostic insights from persisted spans and artifact checksums."""
    span_list = list(spans) if spans is not None else tracing.list_spans(session, trace.id, limit=10000)
    span_ids = {s.id for s in span_list}
    children_map: dict[str | None, list[Span]] = defaultdict(list)
    for sp in span_list:
        parent = sp.parent_span_id if sp.parent_span_id in span_ids else None
        children_map[parent].append(sp)

    # Fetch input artifact SHA-256 checksums in one query to detect identical repeated calls.
    input_checksums: dict[str, str] = {}
    if any(s.input_reference for s in span_list):
        rows = session.execute(
            select(Artifact.id, Artifact.checksum).where(
                Artifact.trace_id == trace.id,
                Artifact.kind == "input",
            )
        ).all()
        input_checksums = {aid: chk for aid, chk in rows}

    llm_ms = 0.0
    tool_ms = 0.0
    retriever_ms = 0.0
    other_leaf_ms = 0.0

    for sp in span_list:
        dur = float(sp.duration_ms or 0.0)
        cat = _category(sp)
        if cat == "llm":
            llm_ms += dur
        elif cat == "tool":
            tool_ms += dur
        elif cat == "retriever":
            retriever_ms += dur
        elif not children_map.get(sp.id):
            other_leaf_ms += dur

    trace_dur = float(trace.duration_ms or 0.0)
    active_ms = llm_ms + tool_ms + retriever_ms + other_leaf_ms
    orchestration_ms = max(0.0, trace_dur - active_ms) if trace_dur > 0 else 0.0
    denom = max(trace_dur, active_ms, 1.0) if (trace_dur > 0 or active_ms > 0) else 0.0

    def _pct(val: float) -> float:
        return round((val / denom) * 100.0, 1) if denom > 0 else 0.0

    time_breakdown = {
        "trace_duration_ms": round(trace_dur, 3) if trace.duration_ms is not None else None,
        "llm_ms": round(llm_ms, 3),
        "tool_ms": round(tool_ms, 3),
        "retriever_ms": round(retriever_ms, 3),
        "other_ms": round(other_leaf_ms, 3),
        "orchestration_ms": round(orchestration_ms, 3),
        "llm_pct": _pct(llm_ms),
        "tool_pct": _pct(tool_ms),
        "retriever_pct": _pct(retriever_ms),
        "other_pct": _pct(other_leaf_ms),
        "orchestration_pct": _pct(orchestration_ms),
    }

    # Bottlenecks: prefer operational/leaf spans when there are multiple spans.
    candidates = [s for s in span_list if not children_map.get(s.id)] or span_list
    slowest_span = None
    with_dur = [s for s in candidates if s.duration_ms is not None]
    if with_dur:
        top = max(with_dur, key=lambda s: float(s.duration_ms or 0.0))
        share = round((float(top.duration_ms or 0.0) / denom) * 100.0, 1) if denom > 0 else None
        slowest_span = {
            "span_id": top.id,
            "name": top.name,
            "span_type": top.span_type,
            "duration_ms": top.duration_ms,
            "share_pct": share,
        }

    top_token_span = None
    token_spans: list[tuple[Span, float]] = []
    for s in span_list:
        tok_val = (s.attributes or {}).get("llm.usage.total_tokens")
        if isinstance(tok_val, int | float) and not isinstance(tok_val, bool):
            token_spans.append((s, float(tok_val)))
    if token_spans:
        total_tok = sum(t for _, t in token_spans)
        top_t_sp, top_t_val = max(token_spans, key=lambda pair: pair[1])
        top_token_span = {
            "span_id": top_t_sp.id,
            "name": top_t_sp.name,
            "span_type": top_t_sp.span_type,
            "total_tokens": int(top_t_val),
            "share_pct": round((top_t_val / total_tok) * 100.0, 1) if total_tok > 0 else None,
        }

    # Failure origin: earliest error span with no failed child.
    error_spans = [s for s in span_list if s.status == "error"]
    failed_parents = {s.parent_span_id for s in error_spans if s.parent_span_id in span_ids}
    origin_candidates = [s for s in error_spans if s.id not in failed_parents] or error_spans
    failure_origin = None
    if origin_candidates:
        orig = origin_candidates[0]
        failure_origin = {
            "span_id": orig.id,
            "name": orig.name,
            "span_type": orig.span_type,
            "error_type": orig.error_type,
            "error_message": orig.error_message,
        }

    # Loop / repetition detection.
    grouped: dict[tuple[str, str], list[Span]] = defaultdict(list)
    for sp in span_list:
        grouped[(sp.span_type, sp.name)].append(sp)

    loops: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []

    for (stype, name), grp in grouped.items():
        if len(grp) < 3:
            continue
        chks = [input_checksums[s.input_reference] for s in grp if s.input_reference in input_checksums]
        max_identical = max(Counter(chks).values()) if chks else 0
        is_operational = stype.lower() in (_TOOL_TYPES | _LLM_TYPES | _RETRIEVER_TYPES)
        if max_identical >= 2 or (is_operational and len(grp) >= 4) or len(grp) >= 5:
            kind = "identical_input_loop" if max_identical >= 2 else "repeated_calls"
            loops.append({
                "name": name,
                "span_type": stype,
                "count": len(grp),
                "identical_input_count": max_identical,
                "kind": kind,
                "span_ids": [s.id for s in grp[:20]],
            })
            detail = (
                f"{max_identical} with identical input"
                if max_identical >= 2
                else f"called {len(grp)} times"
            )
            alerts.append({
                "severity": "warn",
                "code": kind,
                "message": f"Possible loop: {name} ({stype}) ran {len(grp)}x ({detail}).",
                "span_id": grp[0].id,
            })

    orphan_ids = [s.id for s in span_list if s.parent_span_id and s.parent_span_id not in span_ids]
    if orphan_ids:
        alerts.append({
            "severity": "warn",
            "code": "orphan_spans",
            "message": f"{len(orphan_ids)} span(s) reference a missing parent span.",
            "span_id": orphan_ids[0],
        })

    started = trace.started_at.replace(tzinfo=UTC) if trace.started_at.tzinfo is None else trace.started_at
    if trace.status == "running" and (datetime.now(UTC) - started) > _STALE_RUNNING_AGE:
        alerts.append({
            "severity": "warn",
            "code": "stale_running",
            "message": "Trace has been in 'running' status for over 1 hour (missing trace.end?).",
            "span_id": None,
        })

    if failure_origin:
        err_label = failure_origin["error_type"] or "Error"
        alerts.insert(0, {
            "severity": "error",
            "code": "failure_origin",
            "message": f"Failure originated in {failure_origin['name']} ({err_label}).",
            "span_id": failure_origin["span_id"],
        })

    return {
        "trace_id": trace.id,
        "span_count": len(span_list),
        "time_breakdown": time_breakdown,
        "slowest_span": slowest_span,
        "top_token_span": top_token_span,
        "failure_origin": failure_origin,
        "loops": loops,
        "orphan_count": len(orphan_ids),
        "alerts": alerts,
    }
