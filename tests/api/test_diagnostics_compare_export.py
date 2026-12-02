"""Tests for trace diagnostics, comparison, replay diffs, and Markdown/pytest exporters."""

from __future__ import annotations

import ast
from typing import Any

from fastapi.testclient import TestClient

from tests.conftest import ev
from tests.security.test_auth import auth, make_key


def _ingest_agent_run(
    client: TestClient,
    trace_id: str,
    prefix: str,
    *,
    repeat_tool: int = 1,
    fail_tool: bool = False,
    answer: str = "Final answer",
    tokens: int = 120,
    dur_ms: float = 500.0,
) -> dict[str, str]:
    p = prefix.ljust(4, "0")
    root_id = f"{p}root001"
    llm_id = f"{p}llm0001"
    events: list[dict[str, Any]] = [
        ev(f"{p}_e001", "trace.start", trace_id, None, "2026-01-01T10:00:00Z", name="support-agent", tags=["v1"]),
        ev(f"{p}_e002", "span.start", trace_id, root_id, "2026-01-01T10:00:00Z", name="supervisor", span_type="agent",
           input={"query": "Reset password", "api_key": "sk-secretkey123456789012345"}),
        ev(f"{p}_e003", "span.start", trace_id, llm_id, "2026-01-01T10:00:00.1Z", name="chat_completion", span_type="llm",
           parent_span_id=root_id,
           input={"messages": [{"role": "system", "content": "Be helpful"}, {"role": "user", "content": "Reset password"}]}),
        ev(f"{p}_e004", "span.end", trace_id, llm_id, "2026-01-01T10:00:00.3Z", status="ok", duration_ms=200.0,
           output={"choices": [{"message": {"role": "assistant", "content": "Calling lookup"}}]},
           attributes={"llm.model": "gpt-4o-mini", "llm.usage.prompt_tokens": 80, "llm.usage.completion_tokens": 40,
                       "llm.usage.total_tokens": tokens, "cost.estimated_usd": 0.002}),
    ]
    tool_ids: list[str] = []
    for i in range(repeat_tool):
        tid = f"{p}tool{i:03d}"
        tool_ids.append(tid)
        events.append(
            ev(f"{p}_t1_{i}", "span.start", trace_id, tid, f"2026-01-01T10:00:0{i + 1}Z",
               name="lookup_user", span_type="tool", parent_span_id=root_id,
               attributes={"tool.name": "lookup_user"}, input={"email": "alice@example.com"})
        )
        events.append(
            ev(f"{p}_t2_{i}", "span.end", trace_id, tid, f"2026-01-01T10:00:0{i + 1}.1Z",
               status="error" if fail_tool else "ok", duration_ms=100.0,
               output=None if fail_tool else {"user_id": "u1"},
               **({"error": {"type": "TimeoutError", "message": "db timeout"}} if fail_tool else {}))
        )

    events.append(
        ev(f"{p}_e998", "span.end", trace_id, root_id, "2026-01-01T10:00:05Z",
           status="error" if fail_tool else "ok", duration_ms=dur_ms,
           output={"answer": answer},
           **({"error": {"type": "RuntimeError", "message": "tool failed"}} if fail_tool else {}))
    )
    events.append(
        ev(f"{p}_e999", "trace.end", trace_id, None, "2026-01-01T10:00:05Z",
           status="error" if fail_tool else "ok", duration_ms=dur_ms)
    )
    r = client.post("/api/v1/ingest/events", json={"events": events})
    assert r.status_code == 200, r.text
    return {"root": root_id, "llm": llm_id, "tool": tool_ids[0]}


def test_trace_diagnostics_time_split_loops_and_failure_origin(client: TestClient) -> None:
    ids = _ingest_agent_run(client, "diag_trace_01", "dg", repeat_tool=3, fail_tool=True, dur_ms=600.0)
    r = client.get("/api/v1/traces/diag_trace_01/diagnostics")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["time_breakdown"]["llm_ms"] == 200.0
    assert d["time_breakdown"]["tool_ms"] == 300.0
    assert d["slowest_span"]["span_id"] == ids["llm"]
    assert d["top_token_span"]["total_tokens"] == 120
    assert d["failure_origin"]["span_id"] == ids["tool"]
    assert d["failure_origin"]["error_type"] == "TimeoutError"
    assert len(d["loops"]) == 1
    assert d["loops"][0]["kind"] == "identical_input_loop"
    assert d["loops"][0]["identical_input_count"] == 3


def test_trace_comparison_diffs_and_deltas(client: TestClient) -> None:
    _ingest_agent_run(client, "cmp_trace_a", "ca", answer="old answer", tokens=100, dur_ms=400.0)
    _ingest_agent_run(client, "cmp_trace_b", "cb", answer="new answer", tokens=180, dur_ms=650.0, fail_tool=True)
    r = client.get("/api/v1/traces/compare", params={"a": "cmp_trace_a", "b": "cmp_trace_b"})
    assert r.status_code == 200, r.text
    cmp_data = r.json()
    sm = cmp_data["summary"]
    assert sm["duration_delta_ms"] == 250.0
    assert sm["token_delta"] == 80
    assert sm["error_count_delta"] == 2
    assert sm["matched_spans"] == 3
    assert sm["changed_spans"] >= 2
    root_row = next(s for s in cmp_data["spans"] if s["name"] == "supervisor")
    assert root_row["output_changed"] is True
    assert any("-  \"answer\": \"old answer\"" in line for line in root_row["output_diff"])
    assert any("+  \"answer\": \"new answer\"" in line for line in root_row["output_diff"])


def test_export_markdown_and_pytest_formats(client: TestClient) -> None:
    _ingest_agent_run(client, "exp_trace_01", "ex", repeat_tool=2, fail_tool=False, answer="All good")

    md_resp = client.get("/api/v1/traces/exp_trace_01/export", params={"format": "markdown"})
    assert md_resp.status_code == 200
    md = md_resp.text
    assert "# TraceHarbor Report: support-agent" in md
    assert "```mermaid" in md and "flowchart LR" in md
    assert "sk-secretkey123456789012345" not in md
    assert "[REDACTED]" in md

    py_resp = client.get("/api/v1/traces/exp_trace_01/export", params={"format": "pytest"})
    assert py_resp.status_code == 200
    code = py_resp.text
    assert "sk-secretkey123456789012345" not in code
    ast.parse(code)
    ns: dict[str, Any] = {}
    exec(compile(code, "test_exported.py", "exec"), ns)  # noqa: S102
    test_fns = [v for k, v in ns.items() if k.startswith("test_") and callable(v)]
    assert len(test_fns) == 2
    for fn in test_fns:
        fn()


def test_branch_replay_remaps_parents_and_includes_payload_diff(client: TestClient) -> None:
    ids = _ingest_agent_run(client, "br_diff_01", "bd")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "br_diff_01",
        "mode": "branch",
        "overrides": [
            {"span_id": ids["tool"], "override_type": "tool_response", "value": {"user_id": "u999"}},
        ],
    })
    assert r.status_code == 201
    data = r.json()
    branch_id = data["replay_trace_id"]

    # Branch trace graph must have 0 orphans because parent_span_id is remapped.
    graph = client.get(f"/api/v1/traces/{branch_id}/graph").json()
    assert graph["orphan_span_ids"] == []
    assert len(graph["edges"]) == 2

    diff = client.get(f"/api/v1/replays/{data['id']}/diff").json()
    overridden = next(s for s in diff["spans"] if s["override_applied"])
    assert overridden["orig_output"] == {"user_id": "u1"}
    assert overridden["branch_output"] == {"user_id": "u999"}
    assert any("u999" in line for line in overridden["output_diff"])


def test_compare_and_diagnostics_respect_project_isolation(tmp_path) -> None:
    from tracenest.api.app import create_app
    from tracenest.config import load_settings

    s = load_settings(tmp_path / "iso", host="0.0.0.0", allow_remote=True)  # noqa: S104
    ka = make_key(s, "proj-a")
    kb = make_key(s, "proj-b")

    with TestClient(create_app(s)) as c:
        c.post("/api/v1/ingest/events", headers=auth(ka), json={"project": "proj-a", "events": [
            ev("iso_a_01", "trace.start", "trace_iso_a", None, name="a"),
            ev("iso_a_02", "trace.end", "trace_iso_a", None, status="ok", duration_ms=10),
        ]})
        c.post("/api/v1/ingest/events", headers=auth(kb), json={"project": "proj-b", "events": [
            ev("iso_b_01", "trace.start", "trace_iso_b", None, name="b"),
            ev("iso_b_02", "trace.end", "trace_iso_b", None, status="ok", duration_ms=10),
        ]})
        assert c.get("/api/v1/traces/trace_iso_a/diagnostics", headers=auth(kb)).status_code == 404
        assert c.get("/api/v1/traces/compare", params={"a": "trace_iso_a", "b": "trace_iso_b"}, headers=auth(ka)).status_code == 404
