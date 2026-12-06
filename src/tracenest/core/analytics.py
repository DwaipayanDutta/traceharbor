"""Aggregate queries for the dashboard, analytics and tool inspector.

Every number is computed from persisted traces/spans. Nothing is estimated or
invented: cost is summed only from spans that carry ``cost.estimated_usd``
(i.e. models the user priced), and token counts only where reported.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore
from tracenest.core.tracing import read_artifact
from tracenest.storage.models import Environment, Project, Span, Trace

MAX_ROWS = 100_000


@dataclass
class Filters:
    project_ids: list[str] | None = None  # None => unrestricted
    project: str | None = None
    environment: str | None = None
    started_after: datetime | None = None
    started_before: datetime | None = None
    status: str | None = None

    def conds(self) -> list[Any]:
        c: list[Any] = []
        if self.project_ids is not None:
            c.append(Trace.project_id.in_(self.project_ids))
        if self.project:
            c.append(Project.slug == self.project)
        if self.environment:
            c.append(Environment.name == self.environment)
        if self.started_after:
            c.append(Trace.started_at >= self.started_after)
        if self.started_before:
            c.append(Trace.started_at <= self.started_before)
        if self.status:
            c.append(Trace.status == self.status)
        return c


def _trace_join(stmt: Any) -> Any:
    return stmt.join(Project, Project.id == Trace.project_id).outerjoin(
        Environment, Environment.id == Trace.environment_id)


def _span_join(stmt: Any) -> Any:
    return _trace_join(stmt.join(Trace, Trace.id == Span.trace_id))


TOOL_NAME = func.coalesce(
    Span.attributes["tool.name"].as_string(),
    case((Span.span_type == "tool", Span.name), else_=None),
)
MODEL = Span.attributes["llm.model"].as_string()


def percentile(sorted_vals: list[float], p: float) -> float | None:
    """Linear-interpolated percentile of an ascending list."""
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def _db_percentile(session: Session, conds: list[Any], p: float) -> float | None:
    dur = Trace.duration_ms
    base = _trace_join(select(func.count()).select_from(Trace)).where(*conds, dur.is_not(None))
    n = session.scalar(base) or 0
    if n == 0:
        return None
    k = (n - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    q = _trace_join(select(dur).select_from(Trace)).where(*conds, dur.is_not(None)).order_by(dur)
    a = session.scalar(q.limit(1).offset(lo))
    b = session.scalar(q.limit(1).offset(hi)) if hi != lo else a
    if a is None or b is None:
        return None
    return float(a + (b - a) * (k - lo))


def overview(session: Session, f: Filters) -> dict[str, Any]:
    conds = f.conds()
    counts: dict[str | None, int] = {
        row[0]: row[1]
        for row in session.execute(
            _trace_join(select(Trace.status, func.count()).select_from(Trace))
            .where(*conds).group_by(Trace.status)
        )
    }
    total = sum(counts.values())
    ok, err = counts.get("ok", 0), counts.get("error", 0)
    finished = total - counts.get("running", 0)
    agg = session.execute(_trace_join(select(
        func.avg(Trace.duration_ms), func.sum(Trace.total_tokens), func.sum(Trace.cost_usd),
        func.count(Trace.total_tokens), func.count(Trace.cost_usd),
    ).select_from(Trace)).where(*conds)).one()
    failures = session.execute(_span_join(select(Span.error_type, func.count()).select_from(Span))
                               .where(*conds, Span.status == "error")
                               .group_by(Span.error_type).order_by(func.count().desc()).limit(10)).all()
    recent = session.execute(_trace_join(select(Trace, Project.slug, Environment.name).select_from(Trace))
                             .where(*conds).order_by(Trace.started_at.desc()).limit(10)).all()
    failing = session.execute(_span_join(select(
        Span.name, Span.span_type, func.count().label("runs"),
        func.sum(case((Span.status == "error", 1), else_=0)).label("errors")).select_from(Span))
        .where(*conds).group_by(Span.name, Span.span_type)
        .having(func.sum(case((Span.status == "error", 1), else_=0)) > 0)
        .order_by(func.sum(case((Span.status == "error", 1), else_=0)).desc()).limit(10)).all()
    slowest = session.execute(_span_join(select(
        Span.name, Span.span_type, func.count(), func.avg(Span.duration_ms), func.max(Span.duration_ms))
        .select_from(Span)).where(*conds, Span.duration_ms.is_not(None))
        .group_by(Span.name, Span.span_type).order_by(func.avg(Span.duration_ms).desc()).limit(10)).all()
    return {
        "total": total, "ok": ok, "error": err, "running": counts.get("running", 0),
        "cancelled": counts.get("cancelled", 0),
        "success_rate": (ok / finished) if finished else None,
        "avg_latency_ms": float(agg[0]) if agg[0] is not None else None,
        "p50_latency_ms": _db_percentile(session, conds, 0.5),
        "p95_latency_ms": _db_percentile(session, conds, 0.95),
        # tokens/cost are None (not 0) when no span reported them
        "total_tokens": int(agg[1]) if agg[3] else None,
        "cost_usd": float(agg[2]) if agg[4] else None,
        "failure_distribution": [{"error_type": t or "unknown", "count": n} for t, n in failures],
        "recent": [{"id": t.id, "name": t.name, "status": t.status, "started_at": t.started_at,
                    "duration_ms": t.duration_ms, "project": slug, "environment": env,
                    "error_count": t.error_count} for t, slug, env in recent],
        "failing_spans": [{"name": n, "span_type": st, "runs": r, "errors": int(e)} for n, st, r, e in failing],
        "slowest_spans": [{"name": n, "span_type": st, "count": c, "avg_ms": float(a), "max_ms": float(m)}
                          for n, st, c, a, m in slowest],
    }


def timeseries(session: Session, f: Filters, bucket: str = "hour") -> list[dict[str, Any]]:
    rows = session.execute(_trace_join(select(Trace.started_at, Trace.status, Trace.duration_ms).select_from(Trace))
                           .where(*f.conds()).order_by(Trace.started_at).limit(MAX_ROWS)).all()
    groups: dict[str, list[tuple[str, float | None]]] = defaultdict(list)
    for started, status, dur in rows:
        s = started.astimezone(UTC)
        key = s.strftime("%Y-%m-%dT%H:00:00Z") if bucket == "hour" else s.strftime("%Y-%m-%dT00:00:00Z")
        groups[key].append((status, dur))
    out = []
    for key in sorted(groups):
        items = groups[key]
        durs = sorted(d for _, d in items if d is not None)
        out.append({"bucket": key, "total": len(items), "errors": sum(1 for s, _ in items if s == "error"),
                    "avg_ms": (sum(durs) / len(durs)) if durs else None,
                    "p50_ms": percentile(durs, 0.5), "p95_ms": percentile(durs, 0.95)})
    return out


def tools(session: Session, f: Filters) -> list[dict[str, Any]]:
    err = func.sum(case((Span.status == "error", 1), else_=0))
    rows = session.execute(_span_join(select(
        TOOL_NAME.label("tool"), func.count(), err, func.avg(Span.duration_ms),
        func.max(Span.duration_ms), func.max(Span.started_at)).select_from(Span))
        .where(*f.conds(), TOOL_NAME.is_not(None)).group_by(TOOL_NAME)
        .order_by(func.count().desc()).limit(500)).all()
    return [{"name": n, "invocations": c, "errors": int(e or 0),
             "success_rate": (c - int(e or 0)) / c if c else None,
             "avg_ms": float(a) if a is not None else None, "max_ms": float(m) if m is not None else None,
             "last_used": last.replace(tzinfo=UTC) if last and last.tzinfo is None else last}
            for n, c, e, a, m, last in rows]


def _infer_schema(samples: list[Any]) -> dict[str, list[str]]:
    schema: dict[str, set[str]] = defaultdict(set)
    for s in samples:
        if isinstance(s, dict):
            for k, v in s.items():
                schema[k].add("null" if v is None else type(v).__name__)
    return {k: sorted(v) for k, v in sorted(schema.items())}


def tool_detail(session: Session, store: ArtifactStore, f: Filters, name: str) -> dict[str, Any] | None:
    base = _span_join(select(Span).select_from(Span)).where(*f.conds(), TOOL_NAME == name)
    spans = session.scalars(base.order_by(Span.started_at.desc()).limit(50)).all()
    if not spans:
        return None
    inputs = [read_artifact(session, store, s.input_reference) for s in spans[:20]]
    last_output = next((read_artifact(session, store, s.output_reference) for s in spans if s.output_reference), None)
    errors = [s for s in spans if s.status == "error"][:20]
    return {
        "name": name,
        "observed_input_schema": _infer_schema(inputs),  # inferred from recorded calls, not declared
        "schema_note": "Inferred from up to 20 most recent recorded invocations.",
        "last_output": last_output,
        "recent_invocations": [{"span_id": s.id, "trace_id": s.trace_id, "status": s.status,
                                "duration_ms": s.duration_ms, "started_at": s.started_at} for s in spans],
        "error_history": [{"span_id": s.id, "trace_id": s.trace_id, "error_type": s.error_type,
                           "error_message": s.error_message, "started_at": s.started_at} for s in errors],
        "trace_ids": list(dict.fromkeys(s.trace_id for s in spans))[:20],
    }


def models(session: Session, f: Filters) -> list[dict[str, Any]]:
    def tok(key: str) -> Any:
        return func.sum(Span.attributes[key].as_float())

    rows = session.execute(_span_join(select(
        MODEL.label("model"), func.count(), tok("llm.usage.prompt_tokens"),
        tok("llm.usage.completion_tokens"), tok("llm.usage.total_tokens"),
        func.sum(Span.attributes["cost.estimated_usd"].as_float()), func.avg(Span.duration_ms)).select_from(Span))
        .where(*f.conds(), MODEL.is_not(None)).group_by(MODEL).order_by(func.count().desc()).limit(200)).all()
    i = lambda v: int(v) if v is not None else None  # noqa: E731
    return [{"model": m, "calls": c, "prompt_tokens": i(p), "completion_tokens": i(cp), "total_tokens": i(t),
             "cost_usd": float(cost) if cost is not None else None, "avg_ms": float(a) if a is not None else None}
            for m, c, p, cp, t, cost, a in rows]


def agents(session: Session, f: Filters) -> list[dict[str, Any]]:
    err = func.sum(case((Span.status == "error", 1), else_=0))
    rows = session.execute(_span_join(select(
        Span.name, func.count(), err, func.avg(Span.duration_ms), func.max(Span.duration_ms)).select_from(Span))
        .where(*f.conds(), Span.span_type == "agent").group_by(Span.name)
        .order_by(func.count().desc()).limit(200)).all()
    return [{"name": n, "runs": c, "errors": int(e or 0), "avg_ms": float(a) if a is not None else None,
             "max_ms": float(m) if m is not None else None} for n, c, e, a, m in rows]


def facets(session: Session, f: Filters) -> dict[str, list[str]]:
    def distinct(expr: Any, *extra: Any) -> list[str]:
        q = _span_join(select(expr).select_from(Span)).where(*f.conds(), expr.is_not(None), *extra).distinct().limit(200)
        return sorted(str(x) for x in session.scalars(q))

    tag_rows = session.scalars(_trace_join(select(Trace.tags).select_from(Trace)).where(*f.conds())
                               .order_by(Trace.started_at.desc()).limit(2000))
    tags = sorted({t for row in tag_rows for t in (row or [])})[:200]
    envs_q = (_trace_join(select(Environment.name).select_from(Trace))
               .where(*f.conds(), Environment.name.is_not(None)).distinct().limit(100))
    envs = sorted(session.scalars(envs_q))
    return {"models": distinct(MODEL), "tools": distinct(TOOL_NAME),
            "agents": sorted(set(session.scalars(_span_join(select(Span.name).select_from(Span))
                                                 .where(*f.conds(), Span.span_type == "agent").distinct().limit(200)))),
            "tags": tags, "environments": envs}


__all__ = ["Filters", "agents", "facets", "models", "overview", "percentile", "timeseries", "tool_detail", "tools", "json"]
