"""Side-by-side trace comparison and JSON payload diffing."""

from __future__ import annotations

import difflib
import json
from collections import defaultdict
from typing import Any

from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore
from tracenest.core.tracing import list_spans, read_artifact, trace_to_dict
from tracenest.storage.models import Span, Trace


def _pretty_lines(value: Any) -> list[str]:
    if value is None:
        return []
    text = value if isinstance(value, str) else json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    return text.splitlines()


def unified_json_diff(
    a: Any,
    b: Any,
    label_a: str = "before",
    label_b: str = "after",
    max_lines: int = 160,
) -> list[str]:
    """Return bounded unified diff lines between two JSON-serializable values."""
    if a == b:
        return []
    lines = list(difflib.unified_diff(_pretty_lines(a), _pretty_lines(b), fromfile=label_a, tofile=label_b, lineterm=""))
    if len(lines) > max_lines:
        omitted = len(lines) - max_lines
        lines = [*lines[:max_lines], f"... ({omitted} more diff line(s) omitted)"]
    return lines


def _span_brief(sp: Span | None) -> dict[str, Any] | None:
    if sp is None:
        return None
    attrs = sp.attributes or {}
    return {
        "id": sp.id,
        "name": sp.name,
        "span_type": sp.span_type,
        "status": sp.status,
        "duration_ms": sp.duration_ms,
        "error_type": sp.error_type,
        "error_message": sp.error_message,
        "model": attrs.get("llm.model"),
        "total_tokens": attrs.get("llm.usage.total_tokens"),
    }


def _align_spans(spans_a: list[Span], spans_b: list[Span]) -> list[tuple[Span | None, Span | None]]:
    """Align spans by explicit replay provenance when available, else by (span_type, name, order)."""
    by_id_a = {s.id: s for s in spans_a}
    by_id_b = {s.id: s for s in spans_b}
    prov_map: dict[str, Span] = {}
    for sb in spans_b:
        src_id = (sb.attributes or {}).get("replay.source_span_id")
        if isinstance(src_id, str) and src_id in by_id_a and src_id not in prov_map:
            prov_map[src_id] = sb
    if not prov_map:
        for sa in spans_a:
            src_id = (sa.attributes or {}).get("replay.source_span_id")
            if isinstance(src_id, str) and src_id in by_id_b and sa.id not in prov_map:
                prov_map[sa.id] = by_id_b[src_id]

    if prov_map:
        pairs: list[tuple[Span | None, Span | None]] = []
        used_b: set[str] = set()
        for sa in spans_a:
            sb_match = prov_map.get(sa.id)
            if sb_match is not None:
                used_b.add(sb_match.id)
            pairs.append((sa, sb_match))
        for sb in spans_b:
            if sb.id not in used_b:
                pairs.append((None, sb))
        return pairs

    buckets_b: dict[tuple[str, str], list[Span]] = defaultdict(list)
    for sb in spans_b:
        buckets_b[(sb.span_type, sb.name)].append(sb)

    pairs = []
    used_b = set()
    for sa in spans_a:
        q = buckets_b.get((sa.span_type, sa.name))
        if q:
            sb_match = q.pop(0)
            used_b.add(sb_match.id)
            pairs.append((sa, sb_match))
        else:
            pairs.append((sa, None))
    for sb in spans_b:
        if sb.id not in used_b:
            pairs.append((None, sb))
    return pairs


def _num_delta(a: float | int | None, b: float | int | None) -> float | int | None:
    if a is None and b is None:
        return None
    return (b or 0) - (a or 0)


def compare_traces(
    session: Session,
    store: ArtifactStore,
    trace_a: Trace,
    trace_b: Trace,
    *,
    project_a: str | None = None,
    project_b: str | None = None,
) -> dict[str, Any]:
    """Compare two traces span-by-span including payload diffs and metric deltas."""
    spans_a = list_spans(session, trace_a.id, limit=10000)
    spans_b = list_spans(session, trace_b.id, limit=10000)
    aligned = _align_spans(spans_a, spans_b)

    rows: list[dict[str, Any]] = []
    matched = 0
    changed = 0
    only_a = 0
    only_b = 0

    for sa, sb in aligned:
        in_a = read_artifact(session, store, sa.input_reference) if sa else None
        out_a = read_artifact(session, store, sa.output_reference) if sa else None
        in_b = read_artifact(session, store, sb.input_reference) if sb else None
        out_b = read_artifact(session, store, sb.output_reference) if sb else None

        if sa and sb:
            match_type = "matched"
            matched += 1
        elif sa:
            match_type = "only_a"
            only_a += 1
        else:
            match_type = "only_b"
            only_b += 1

        status_changed = bool(sa and sb and sa.status != sb.status)
        error_changed = bool(sa and sb and (sa.error_type, sa.error_message) != (sb.error_type, sb.error_message))
        input_changed = bool(sa and sb and in_a != in_b)
        output_changed = bool(sa and sb and out_a != out_b)
        if sa and sb and (status_changed or error_changed or input_changed or output_changed):
            changed += 1

        dur_delta: float | None = None
        if sa and sb and sa.duration_ms is not None and sb.duration_ms is not None:
            dur_delta = round(sb.duration_ms - sa.duration_ms, 3)

        ref = sa or sb
        assert ref is not None
        rows.append({
            "match_type": match_type,
            "name": ref.name,
            "span_type": ref.span_type,
            "span_a": _span_brief(sa),
            "span_b": _span_brief(sb),
            "status_changed": status_changed,
            "error_changed": error_changed,
            "input_changed": input_changed,
            "output_changed": output_changed,
            "duration_delta_ms": dur_delta,
            "a_input": in_a,
            "b_input": in_b,
            "a_output": out_a,
            "b_output": out_b,
            "input_diff": unified_json_diff(in_a, in_b, "trace_a.input", "trace_b.input") if (sa and sb and input_changed) else [],
            "output_diff": unified_json_diff(out_a, out_b, "trace_a.output", "trace_b.output") if (sa and sb and output_changed) else [],
        })

    dur_diff = (
        round((trace_b.duration_ms or 0.0) - (trace_a.duration_ms or 0.0), 3)
        if trace_a.duration_ms is not None or trace_b.duration_ms is not None
        else None
    )
    cost_diff = (
        round((trace_b.cost_usd or 0.0) - (trace_a.cost_usd or 0.0), 8)
        if trace_a.cost_usd is not None or trace_b.cost_usd is not None
        else None
    )

    return {
        "trace_a": trace_to_dict(trace_a, project_a),
        "trace_b": trace_to_dict(trace_b, project_b),
        "summary": {
            "duration_delta_ms": dur_diff,
            "span_count_delta": trace_b.span_count - trace_a.span_count,
            "error_count_delta": trace_b.error_count - trace_a.error_count,
            "token_delta": _num_delta(trace_a.total_tokens, trace_b.total_tokens),
            "cost_delta_usd": cost_diff,
            "matched_spans": matched,
            "changed_spans": changed,
            "only_a_spans": only_a,
            "only_b_spans": only_b,
        },
        "spans": rows,
    }
