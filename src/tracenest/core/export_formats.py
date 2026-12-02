"""Human- and test-friendly trace exporters: Markdown incident reports and pytest fixtures."""

from __future__ import annotations

import json
import pprint
import re
from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest._version import __version__
from tracenest.artifacts.store import ArtifactStore
from tracenest.config import Settings
from tracenest.core.diagnostics import analyze_trace
from tracenest.core.ingestion import redactor_from_settings
from tracenest.core.tracing import list_spans, read_artifact
from tracenest.storage.models import Span, SpanEvent, Trace


def _mermaid_label(text: str) -> str:
    clean = re.sub(r"[\r\n\"`\[\]{}]+", " ", text).strip()
    return clean[:60]


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _pretty_block(value: Any, limit: int = 3000) -> str:
    text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False, default=str)
    if len(text) > limit:
        return text[:limit] + f"\n... [truncated {len(text) - limit} chars]"
    return text


def export_markdown(
    session: Session,
    store: ArtifactStore,
    trace: Trace,
    project_slug: str,
    settings: Settings,
    *,
    redact: bool = True,
) -> str:
    """Render a trace as a GitHub-flavored Markdown report with diagnostics and Mermaid flow."""
    red = redactor_from_settings(settings)
    r = (lambda v: red.redact(v)) if redact else (lambda v: v)
    spans = list_spans(session, trace.id, limit=10000)
    links = list(session.scalars(select(SpanEvent).where(SpanEvent.trace_id == trace.id, SpanEvent.event_type == "link")))
    diag = analyze_trace(session, trace, spans)

    lines: list[str] = [
        f"# TraceHarbor Report: {_md_escape(trace.name)}",
        "",
        f"- **Trace ID:** `{trace.id}`",
        f"- **Project:** `{project_slug}`",
        f"- **Status:** `{trace.status}`",
        f"- **Started:** `{trace.started_at.isoformat()}`",
        f"- **Duration:** `{trace.duration_ms:.1f} ms`" if trace.duration_ms is not None else "- **Duration:** `-`",
        f"- **Spans / Errors:** `{trace.span_count}` spans · `{trace.error_count}` errors",
    ]
    if trace.total_tokens is not None:
        lines.append(f"- **Total Tokens:** `{trace.total_tokens}`")
    if trace.cost_usd is not None:
        lines.append(f"- **Estimated Cost:** `${trace.cost_usd:.6f}`")
    if trace.tags:
        lines.append(f"- **Tags:** {', '.join(f'`{t}`' for t in trace.tags)}")
    lines.append(f"- **Exported By:** TraceHarbor `v{__version__}` ({'sanitized' if redact else 'unsanitized'})")
    lines.append("")

    # Diagnostics section
    tb = diag["time_breakdown"]
    lines.extend([
        "## Diagnostics",
        "",
        f"- **Time Split:** LLM `{tb['llm_ms']} ms` ({tb['llm_pct']}%) · Tools `{tb['tool_ms']} ms` ({tb['tool_pct']}%) · Retriever `{tb['retriever_ms']} ms` ({tb['retriever_pct']}%) · Orchestration `{tb['orchestration_ms']} ms` ({tb['orchestration_pct']}%)",
    ])
    if diag["slowest_span"]:
        s = diag["slowest_span"]
        lines.append(f"- **Slowest Span:** `{s['name']}` ({s['span_type']}) — `{s['duration_ms']} ms`")
    if diag["top_token_span"]:
        t = diag["top_token_span"]
        lines.append(f"- **Top Token Span:** `{t['name']}` — `{t['total_tokens']}` tokens ({t['share_pct']}%)")
    if diag["alerts"]:
        lines.append("")
        for a in diag["alerts"]:
            lines.append(f"> **{a['severity'].upper()}:** {a['message']}")
    lines.append("")

    # Mermaid flowchart (capped at 60 nodes so large traces remain readable)
    if spans:
        shown = spans[:60]
        shown_ids = {s.id for s in shown}
        alias = {s.id: f"s{i}" for i, s in enumerate(shown)}
        lines.extend(["## Execution Flow", "", "```mermaid", "flowchart LR"])
        for sp in shown:
            dur = f"{sp.duration_ms:.0f}ms" if sp.duration_ms is not None else "-"
            lbl = _mermaid_label(f"{sp.name} [{sp.span_type} | {sp.status} | {dur}]")
            lines.append(f'  {alias[sp.id]}["{lbl}"]')
        for sp in shown:
            if sp.parent_span_id and sp.parent_span_id in shown_ids:
                lines.append(f"  {alias[sp.parent_span_id]} --> {alias[sp.id]}")
        for ln in links:
            src = (ln.payload or {}).get("span_id")
            if isinstance(src, str) and src in shown_ids and ln.span_id in shown_ids:
                lines.append(f"  {alias[src]} -. link .-> {alias[ln.span_id]}")
        lines.extend(["```", ""])
        if len(spans) > len(shown):
            lines.append(f"*Diagram truncated to first {len(shown)} of {len(spans)} spans.*")
            lines.append("")

    # Span table
    ids = {s.id for s in spans}
    children: dict[str | None, list[Span]] = defaultdict(list)
    for sp in spans:
        children[sp.parent_span_id if sp.parent_span_id in ids else None].append(sp)

    ordered: list[tuple[int, Span]] = []

    def walk(parent: str | None, depth: int, seen: set[str]) -> None:
        for child in children.get(parent, []):
            if child.id in seen:
                continue
            seen.add(child.id)
            ordered.append((depth, child))
            walk(child.id, depth + 1, seen)

    walk(None, 0, set())

    lines.extend([
        "## Spans",
        "",
        "| Span | Type | Status | Duration | Tokens | Error |",
        "|---|---|---|---:|---:|---|",
    ])
    for depth, sp in ordered:
        indent = "↳ " * min(depth, 5)
        dur = f"{sp.duration_ms:.1f} ms" if sp.duration_ms is not None else "-"
        tok = (sp.attributes or {}).get("llm.usage.total_tokens")
        tok_s = str(tok) if tok is not None else "-"
        err_s = _md_escape(sp.error_type or "-")
        lines.append(f"| {indent}`{_md_escape(sp.name)}` | `{_md_escape(sp.span_type)}` | `{sp.status}` | {dur} | {tok_s} | {err_s} |")
    lines.append("")

    # Failed spans and root details
    notable = [sp for _, sp in ordered if sp.status == "error" or sp.parent_span_id is None]
    if notable:
        lines.extend(["## Notable Span Details", ""])
        for sp in notable[:15]:
            lines.append(f"### `{_md_escape(sp.name)}` (`{sp.span_type}`, `{sp.status}`)")
            lines.append("")
            err_art = r(read_artifact(session, store, sp.error_reference))
            if err_art:
                lines.extend(["**Error:**", "```json", _pretty_block(err_art), "```", ""])
            elif sp.error_type or sp.error_message:
                lines.append(f"**Error:** `{sp.error_type}`: {red.redact_str(sp.error_message or '') if redact else (sp.error_message or '')}")
                lines.append("")
            inp = r(read_artifact(session, store, sp.input_reference))
            if inp is not None:
                lines.extend(["**Input:**", "```json", _pretty_block(inp), "```", ""])
            out = r(read_artifact(session, store, sp.output_reference))
            if out is not None:
                lines.extend(["**Output:**", "```json", _pretty_block(out), "```", ""])

    return "\n".join(lines).rstrip() + "\n"


def _safe_ident(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_]+", "_", raw).strip("_").lower()
    return s or "trace"


def export_pytest(
    session: Session,
    store: ArtifactStore,
    trace: Trace,
    project_slug: str,
    settings: Settings,
    *,
    redact: bool = True,
) -> str:
    """Generate a standalone runnable pytest regression fixture from a recorded trace."""
    red = redactor_from_settings(settings)
    r = (lambda v: red.redact(v)) if redact else (lambda v: v)
    spans = list_spans(session, trace.id, limit=10000)

    recorded_spans: list[dict[str, Any]] = []
    tool_fixtures: dict[str, list[dict[str, Any]]] = defaultdict(list)
    llm_fixtures: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for sp in spans:
        attrs = r(sp.attributes or {})
        inp = r(read_artifact(session, store, sp.input_reference))
        out = r(read_artifact(session, store, sp.output_reference))
        err = r(read_artifact(session, store, sp.error_reference))
        entry = {
            "id": sp.id,
            "parent_span_id": sp.parent_span_id,
            "name": sp.name,
            "span_type": sp.span_type,
            "status": sp.status,
            "duration_ms": sp.duration_ms,
            "input": inp,
            "output": out,
            "error": err or ({"type": sp.error_type, "message": sp.error_message} if sp.error_type else None),
        }
        recorded_spans.append(entry)

        tool_name = attrs.get("tool.name") or (sp.name if sp.span_type in ("tool", "tool_call") else None)
        if tool_name:
            tool_fixtures[str(tool_name)].append({
                "input": inp,
                "output": out,
                "status": sp.status,
                "error": entry["error"],
            })
        if sp.span_type in ("llm", "model", "chat") or "llm.model" in attrs:
            llm_fixtures[sp.name].append({
                "model": attrs.get("llm.model"),
                "input": inp,
                "output": out,
                "status": sp.status,
            })

    trace_meta = {
        "id": trace.id,
        "name": trace.name,
        "project": project_slug,
        "status": trace.status,
        "span_count": trace.span_count,
        "error_count": trace.error_count,
        "sanitized": redact,
    }
    fn_suffix = _safe_ident(f"{trace.name}_{trace.id[:8]}")
    safe_doc_name = trace.name.replace('"""', "'''")

    return f'''"""Regression fixture exported by TraceHarbor v{__version__}.

Source trace: {trace.id} ({safe_doc_name})
Project:      {project_slug}
Sanitized:    {redact}

Run directly:
    pytest test_trace_{trace.id[:16]}.py
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

TRACE_META = {pprint.pformat(trace_meta, width=100, sort_dicts=False)}

RECORDED_SPANS: list[dict[str, Any]] = {pprint.pformat(recorded_spans, width=100, sort_dicts=False)}

TOOL_FIXTURES: dict[str, list[dict[str, Any]]] = {pprint.pformat(dict(tool_fixtures), width=100, sort_dicts=False)}

LLM_FIXTURES: dict[str, list[dict[str, Any]]] = {pprint.pformat(dict(llm_fixtures), width=100, sort_dicts=False)}


class RecordedFixtureStub:
    """In-memory deterministic fixture provider built from recorded trace spans."""

    def __init__(self) -> None:
        self._tool_idx: dict[str, int] = defaultdict(int)
        self._llm_idx: dict[str, int] = defaultdict(int)

    def next_tool_output(self, tool_name: str) -> Any:
        calls = TOOL_FIXTURES.get(tool_name, [])
        idx = self._tool_idx[tool_name]
        if idx >= len(calls):
            raise AssertionError(f"Unexpected tool call to {{tool_name!r}} (#{{idx + 1}})")
        self._tool_idx[tool_name] = idx + 1
        call = calls[idx]
        if call["status"] == "error" and call.get("error"):
            err = call["error"]
            raise RuntimeError(f"{{err.get('type', 'ToolError')}}: {{err.get('message', '')}}")
        return call["output"]

    def next_llm_output(self, span_name: str) -> Any:
        calls = LLM_FIXTURES.get(span_name, [])
        idx = self._llm_idx[span_name]
        if idx >= len(calls):
            raise AssertionError(f"Unexpected LLM call to {{span_name!r}} (#{{idx + 1}})")
        self._llm_idx[span_name] = idx + 1
        return calls[idx]["output"]


def test_trace_contract_{fn_suffix}() -> None:
    """Verify the recorded trace structure and fixture completeness."""
    assert TRACE_META["id"] == {trace.id!r}
    assert len(RECORDED_SPANS) == {len(recorded_spans)}
    expected_tools = {sorted(tool_fixtures)!r}
    assert sorted(TOOL_FIXTURES) == expected_tools


def test_fixture_stub_replay_{fn_suffix}() -> None:
    """Smoke-test deterministic fixture playback order; plug in your agent runner here."""
    stub = RecordedFixtureStub()
    for tool_name, calls in TOOL_FIXTURES.items():
        for call in calls:
            if call["status"] == "error" and call.get("error"):
                try:
                    stub.next_tool_output(tool_name)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError(f"Expected error from {{tool_name!r}}")
            else:
                assert stub.next_tool_output(tool_name) == call["output"]

    for llm_name, calls in LLM_FIXTURES.items():
        for call in calls:
            assert stub.next_llm_output(llm_name) == call["output"]

    # Example: wire your agent with monkeypatch/dependency injection:
    # result = my_agent(RECORDED_SPANS[0]["input"], tools=stub.next_tool_output)
    # assert result == RECORDED_SPANS[0]["output"]
'''
