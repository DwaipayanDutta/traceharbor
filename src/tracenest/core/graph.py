"""Execution graph/timeline construction from *observed* data only.

Edges are exactly the recorded parent->child relationships plus explicit span
links. Nothing is inferred from timing, naming or ordering.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any


def _node(sp: Any) -> dict[str, Any]:
    return {
        "id": sp.id, "name": sp.name, "span_type": sp.span_type, "status": sp.status,
        "duration_ms": sp.duration_ms, "started_at": sp.started_at,
        "error_type": sp.error_type,
    }


def build_graph(spans: Iterable[Any], links: Iterable[Any] = ()) -> dict[str, Any]:
    spans = list(spans)
    ids = {s.id for s in spans}
    nodes = [_node(s) for s in spans]
    edges: list[dict[str, Any]] = []
    orphans: list[str] = []
    for s in spans:
        if s.parent_span_id:
            if s.parent_span_id in ids:
                edges.append({"source": s.parent_span_id, "target": s.id, "kind": "parent"})
            else:
                orphans.append(s.id)  # parent never observed: reported, not invented
    for ln in links:
        p = ln.payload or {}
        if ln.span_id in ids and p.get("span_id") in ids:
            edges.append({"source": p["span_id"], "target": ln.span_id, "kind": "link"})
    roots = [s.id for s in spans if not s.parent_span_id]
    return {"nodes": nodes, "edges": edges, "roots": roots, "orphan_span_ids": orphans}


def build_timeline(spans: Iterable[Any], trace_started: datetime) -> list[dict[str, Any]]:
    rows = []
    for s in sorted(spans, key=lambda x: x.started_at):
        rows.append({
            "id": s.id, "parent_span_id": s.parent_span_id, "name": s.name, "span_type": s.span_type,
            "status": s.status, "offset_ms": round((s.started_at - trace_started).total_seconds() * 1000, 3),
            "duration_ms": s.duration_ms,
        })
    return rows
