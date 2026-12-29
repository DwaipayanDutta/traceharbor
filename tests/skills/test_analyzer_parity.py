"""Tests and backend parity checks for skills/traceharbor-forensics/scripts/analyze_bundle.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tracenest.artifacts.store import ArtifactStore
from tracenest.config import Settings
from tracenest.core import bundle as core_bundle
from tracenest.core import compare as core_compare
from tracenest.core import diagnostics as core_diag
from tracenest.core import tracing as core_tracing
from tracenest.core.ingestion import IngestionService
from tracenest.schemas.events import IngestRequest
from tracenest.storage.database import Database

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "traceharbor-forensics"
    / "scripts"
    / "analyze_bundle.py"
)


def _load_mod() -> Any:
    spec = importlib.util.spec_from_file_location("analyze_bundle_standalone", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["analyze_bundle_standalone"] = mod
    spec.loader.exec_module(mod)
    return mod


MOD = _load_mod()


def _make_bundle(
    *,
    trace_id: str = "a" * 32,
    name: str = "demo-workflow",
    status: str = "ok",
    started_at: str = "2026-12-01T10:00:00Z",
    duration_ms: float | None = 300.0,
    sanitized: bool = False,
    spans: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "format": "tracenest.bundle",
        "version": 1,
        "exported_by": "tracenest 0.4.0",
        "sanitized": sanitized,
        "project": "demo",
        "trace": {
            "id": trace_id,
            "name": name,
            "status": status,
            "started_at": started_at,
            "ended_at": "2026-12-01T10:00:00.300000+00:00" if status != "running" else None,
            "duration_ms": duration_ms,
            "metadata": {},
            "tags": ["unit-test"],
        },
        "spans": spans if spans is not None else [],
    }


def _span(
    sid: str,
    name: str = "step",
    span_type: str = "tool",
    *,
    parent_span_id: str | None = None,
    status: str = "ok",
    started_at: str = "2026-12-01T10:00:00Z",
    duration_ms: float | None = 100.0,
    attributes: dict[str, Any] | None = None,
    inp: Any = None,
    out: Any = None,
    error: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": sid,
        "parent_span_id": parent_span_id,
        "name": name,
        "span_type": span_type,
        "status": status,
        "started_at": started_at,
        "ended_at": None if status == "running" else started_at,
        "duration_ms": duration_ms,
        "attributes": attributes or {},
        "input": inp,
        "output": out,
        "error": error,
        "events": events or [],
    }


def _ingest_and_export(
    tmp_path: Path,
    events: list[dict[str, Any]],
    trace_id: str,
    *,
    project: str = "parity-proj",
    redact: bool = True,
) -> tuple[dict[str, Any], dict[str, Any], Database, ArtifactStore]:
    db_dir = tmp_path / f"db_{trace_id}"
    settings = Settings(data_dir=db_dir, open_browser=False)
    db = Database(settings)
    store = ArtifactStore(settings.artifacts_dir)
    svc = IngestionService(db, store, settings)
    svc.ingest(IngestRequest.model_validate({"project": project, "events": events}))
    with db.session() as ses:
        tr = core_tracing.get_trace(ses, trace_id)
        assert tr is not None
        backend_diag = core_diag.analyze_trace(ses, tr)
        raw_bundle = "".join(core_bundle.export_bundle(ses, store, tr, project, settings, redact=redact))
    return json.loads(raw_bundle), backend_diag, db, store


def test_validation_rejects_malformed_and_unsupported_inputs(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    res = subprocess.run([sys.executable, str(SCRIPT), str(bad_json)], capture_output=True, text=True)
    assert res.returncode == 2 and "valid UTF-8 JSON" in res.stderr

    wrong_fmt = tmp_path / "fmt.json"
    wrong_fmt.write_text(json.dumps({"format": "other", "version": 1}), encoding="utf-8")
    res2 = subprocess.run([sys.executable, str(SCRIPT), str(wrong_fmt)], capture_output=True, text=True)
    assert res2.returncode == 2 and "Unsupported format" in res2.stderr

    wrong_ver = tmp_path / "ver.json"
    wrong_ver.write_text(json.dumps({"format": "tracenest.bundle", "version": 2}), encoding="utf-8")
    res3 = subprocess.run([sys.executable, str(SCRIPT), str(wrong_ver)], capture_output=True, text=True)
    assert res3.returncode == 2 and "Unsupported bundle version" in res3.stderr

    dup_ids = _make_bundle(spans=[_span("1" * 16), _span("1" * 16)])
    with pytest.raises(MOD.BundleValidationError, match="Duplicate span id"):
        MOD.validate_bundle_dict(dup_ids)


def test_empty_trace_and_missing_token_cost_metadata() -> None:
    b = _make_bundle(duration_ms=None, spans=[])
    r = MOD.analyze_bundle(b)
    assert r["span_count"] == 0
    assert r["summary"]["error_count"] == 0
    assert r["summary"]["total_tokens"] is None
    assert r["summary"]["cost_usd"] is None
    assert r["slowest_span"] is None
    assert r["top_token_span"] is None
    assert r["failure_origin"] is None
    assert r["alerts"] == []


def test_tokens_cost_slowest_failure_origin_and_orphans() -> None:
    root = "1" * 16
    llm = "2" * 16
    tool = "3" * 16
    orphan = "4" * 16
    b = _make_bundle(
        status="error",
        duration_ms=600.0,
        spans=[
            _span(root, "supervisor", "agent", status="error", duration_ms=600.0,
                  error={"type": "RuntimeError", "message": "wrapped"}),
            _span(llm, "chat", "llm", parent_span_id=root, duration_ms=250.0,
                  attributes={"llm.model": "m1", "llm.usage.total_tokens": 120, "cost.estimated_usd": 0.002}),
            _span(tool, "lookup", "tool", parent_span_id=root, status="error", duration_ms=50.0,
                  attributes={"tool.name": "lookup"},
                  error={"type": "TimeoutError", "message": "db timeout"},
                  events=[{"type": "retry", "payload": {"attempt": 1}, "timestamp": "2026-12-01T10:00:00Z"}]),
            _span(orphan, "detached", "tool", parent_span_id="9" * 16, duration_ms=10.0),
        ],
    )
    r = MOD.analyze_bundle(b)
    assert r["summary"]["total_tokens"] == 120
    assert r["summary"]["cost_usd"] == 0.002
    assert r["summary"]["retry_event_count"] == 1
    assert r["slowest_span"]["span_id"] == llm
    assert r["top_token_span"]["span_id"] == llm
    assert r["failure_origin"]["span_id"] == tool
    assert r["failure_origin"]["error_type"] == "TimeoutError"
    assert r["orphan_count"] == 1
    assert r["orphan_span_ids"] == [orphan]
    assert r["alerts"][0]["code"] == "failure_origin"


def test_canonical_vs_legacy_checksum_key_order() -> None:
    """Demonstrate intentional improvement of canonical hashing over legacy unsorted hashing."""
    spans = [
        _span("1" * 16, "lookup", "tool", inp={"b": 2, "a": 1}),
        _span("2" * 16, "lookup", "tool", inp={"a": 1, "b": 2}),
        _span("3" * 16, "lookup", "tool", inp={"c": 3}),
    ]
    b = _make_bundle(spans=spans)
    legacy = MOD.analyze_bundle(b, checksum_mode="legacy")
    canonical = MOD.analyze_bundle(b, checksum_mode="canonical")
    # Legacy hashes unsorted dict keys -> misses the identical-input pair (len=3 < 4).
    assert legacy["loops"] == []
    # Canonical hashes sorted dict keys -> detects identical_input_loop (2 identical).
    assert len(canonical["loops"]) == 1
    assert canonical["loops"][0]["kind"] == "identical_input_loop"
    assert canonical["loops"][0]["identical_input_count"] == 2


def test_truncated_inputs_not_counted_as_identical_loop() -> None:
    trunc = {"_truncated": True, "original_bytes": 300000, "preview": "{\"x\": \"aaa"}
    spans = [
        _span("1" * 16, "big_tool", "tool", inp=trunc),
        _span("2" * 16, "big_tool", "tool", inp=trunc),
        _span("3" * 16, "big_tool", "tool", inp={"other": 1}),
    ]
    r = MOD.analyze_bundle(_make_bundle(spans=spans), checksum_mode="canonical")
    assert r["loops"] == []
    assert r["summary"]["truncated_input_count"] == 2
    assert any(a["code"] == "truncated_inputs" for a in r["alerts"])


def test_sanitized_bundle_warns_when_redacted_inputs_match() -> None:
    spans = [
        _span("1" * 16, "auth_call", "tool", inp={"token": "[REDACTED]"}),
        _span("2" * 16, "auth_call", "tool", inp={"token": "[REDACTED]"}),
        _span("3" * 16, "auth_call", "tool", inp={"token": "ok"}),
    ]
    r = MOD.analyze_bundle(_make_bundle(sanitized=True, spans=spans))
    assert len(r["loops"]) == 1
    assert r["loops"][0]["redacted_input_involved"] is True
    assert any(a["code"] == "sanitized_loop_uncertainty" for a in r["alerts"])


def test_null_inputs_excluded_from_identical_loop_detection() -> None:
    spans = [
        _span("1" * 16, "noop_tool", "tool", inp=None),
        _span("2" * 16, "noop_tool", "tool", inp=None),
        _span("3" * 16, "noop_tool", "tool", inp=None),
    ]
    r = MOD.analyze_bundle(_make_bundle(spans=spans))
    assert r["loops"] == []
    assert r["summary"]["null_input_count"] == 3
    assert any("input': null" in msg for msg in r["evidence"]["unknown_or_unverified"])


def test_stale_running_deterministic_now_and_timezones() -> None:
    b = _make_bundle(
        status="running",
        started_at="2026-12-01T10:00:00+02:00",  # 08:00:00Z
        duration_ms=None,
        spans=[_span("1" * 16, status="running", started_at="2026-12-01T10:00:00+02:00", duration_ms=None)],
    )
    not_stale = MOD.analyze_bundle(b, now=datetime(2026, 12, 1, 8, 30, tzinfo=UTC))
    stale = MOD.analyze_bundle(b, now=datetime(2026, 12, 1, 9, 5, tzinfo=UTC))
    assert not any(a["code"] == "stale_running" for a in not_stale["alerts"])
    assert any(a["code"] == "stale_running" for a in stale["alerts"])


def test_backend_diagnostics_parity_legacy_mode(tmp_path: Path) -> None:
    """With legacy checksum mode and non-null inputs, core diagnostic fields match exactly."""
    tid = "b" * 32
    root = "r" * 16
    llm = "l" * 16
    events: list[dict[str, Any]] = [
        {"event_id": "pe000001", "type": "trace.start", "trace_id": tid, "timestamp": "2026-01-01T10:00:00Z",
         "data": {"name": "parity-agent"}},
        {"event_id": "pe000002", "type": "span.start", "trace_id": tid, "span_id": root,
         "timestamp": "2026-01-01T10:00:00Z", "data": {"name": "root", "span_type": "agent", "input": {"q": "hi"}}},
        {"event_id": "pe000003", "type": "span.start", "trace_id": tid, "span_id": llm,
         "timestamp": "2026-01-01T10:00:00.1Z",
         "data": {"name": "chat", "span_type": "llm", "parent_span_id": root, "input": {"prompt": "hi"}}},
        {"event_id": "pe000004", "type": "span.end", "trace_id": tid, "span_id": llm,
         "timestamp": "2026-01-01T10:00:00.3Z",
         "data": {"status": "ok", "duration_ms": 200.0, "output": {"text": "ok"},
                  "attributes": {"llm.model": "m1", "llm.usage.total_tokens": 55, "cost.estimated_usd": 0.001}}},
    ]
    for i in range(3):
        sid = f"t{i:015d}"
        events.append({"event_id": f"pt1_{i:04d}", "type": "span.start", "trace_id": tid, "span_id": sid,
                       "timestamp": f"2026-01-01T10:00:0{i + 1}Z",
                       "data": {"name": "lookup", "span_type": "tool", "parent_span_id": root,
                                "attributes": {"tool.name": "lookup"}, "input": {"id": "same"}}})
        events.append({"event_id": f"pt2_{i:04d}", "type": "span.end", "trace_id": tid, "span_id": sid,
                       "timestamp": f"2026-01-01T10:00:0{i + 1}.1Z",
                       "data": {"status": "error" if i == 0 else "ok", "duration_ms": 100.0,
                                **({"error": {"type": "KeyError", "message": "missing"}} if i == 0 else {"output": {"ok": True}})}})
    events.append({"event_id": "pe000008", "type": "span.end", "trace_id": tid, "span_id": root,
                   "timestamp": "2026-01-01T10:00:04Z", "data": {"status": "error", "duration_ms": 600.0}})
    events.append({"event_id": "pe000009", "type": "trace.end", "trace_id": tid,
                   "timestamp": "2026-01-01T10:00:04Z", "data": {"status": "error", "duration_ms": 600.0}})

    exported, backend_diag, db, _store = _ingest_and_export(tmp_path, events, tid, redact=False)
    try:
        standalone = MOD.analyze_bundle(exported, checksum_mode="legacy", now=datetime(2026, 1, 1, 11, 0, tzinfo=UTC))
        for field in (
            "trace_id",
            "span_count",
            "time_breakdown",
            "slowest_span",
            "top_token_span",
            "failure_origin",
            "loops",
            "orphan_count",
            "alerts",
        ):
            assert standalone[field] == backend_diag[field], f"Mismatch in {field}"
    finally:
        db.dispose()


def test_backend_compare_parity_provenance_and_fifo(tmp_path: Path) -> None:
    tid_a = "c" * 32
    tid_b = "d" * 32
    settings = Settings(data_dir=tmp_path / "cmpdb", open_browser=False)
    db = Database(settings)
    store = ArtifactStore(settings.artifacts_dir)
    svc = IngestionService(db, store, settings)
    svc.ingest(IngestRequest.model_validate({"project": "p", "events": [
        {"event_id": "ca000001", "type": "trace.start", "trace_id": tid_a, "timestamp": "2026-01-01T10:00:00Z", "data": {"name": "a"}},
        {"event_id": "ca000002", "type": "span.start", "trace_id": tid_a, "span_id": "sa000001", "timestamp": "2026-01-01T10:00:00Z",
         "data": {"name": "tool_x", "span_type": "tool", "input": {"k": 1}}},
        {"event_id": "ca000003", "type": "span.end", "trace_id": tid_a, "span_id": "sa000001", "timestamp": "2026-01-01T10:00:01Z",
         "data": {"status": "ok", "duration_ms": 100.0, "output": {"v": "old"}, "attributes": {"llm.usage.total_tokens": 10}}},
        {"event_id": "ca000004", "type": "trace.end", "trace_id": tid_a, "timestamp": "2026-01-01T10:00:01Z",
         "data": {"status": "ok", "duration_ms": 100.0}},
    ]}))
    svc.ingest(IngestRequest.model_validate({"project": "p", "events": [
        {"event_id": "cb000001", "type": "trace.start", "trace_id": tid_b, "timestamp": "2026-01-01T11:00:00Z", "data": {"name": "b"}},
        {"event_id": "cb000002", "type": "span.start", "trace_id": tid_b, "span_id": "sb000001", "timestamp": "2026-01-01T11:00:00Z",
         "data": {"name": "tool_x", "span_type": "tool", "input": {"k": 1}, "attributes": {"replay.source_span_id": "sa000001"}}},
        {"event_id": "cb000003", "type": "span.end", "trace_id": tid_b, "span_id": "sb000001", "timestamp": "2026-01-01T11:00:02Z",
         "data": {"status": "ok", "duration_ms": 250.0, "output": {"v": "new"}, "attributes": {"llm.usage.total_tokens": 30}}},
        {"event_id": "cb000004", "type": "trace.end", "trace_id": tid_b, "timestamp": "2026-01-01T11:00:02Z",
         "data": {"status": "ok", "duration_ms": 250.0}},
    ]}))
    try:
        with db.session() as ses:
            ta = core_tracing.get_trace(ses, tid_a)
            tb = core_tracing.get_trace(ses, tid_b)
            assert ta and tb
            backend_cmp = core_compare.compare_traces(ses, store, ta, tb, project_a="p", project_b="p")
            bundle_a = json.loads("".join(core_bundle.export_bundle(ses, store, ta, "p", settings, redact=False)))
            bundle_b = json.loads("".join(core_bundle.export_bundle(ses, store, tb, "p", settings, redact=False)))
        standalone_cmp = MOD.compare_bundles(bundle_a, bundle_b)
        assert standalone_cmp["alignment_strategy"] == "provenance_b_to_a"
        assert standalone_cmp["summary"] == backend_cmp["summary"]
        assert standalone_cmp["spans"][0]["output_diff"] == backend_cmp["spans"][0]["output_diff"]
    finally:
        db.dispose()

    # FIFO fallback when no replay.source_span_id is present.
    fa = _make_bundle(spans=[
        _span("1" * 16, "worker", "tool", started_at="2026-12-01T10:00:00Z", out={"seq": 1}),
        _span("2" * 16, "worker", "tool", started_at="2026-12-01T10:00:01Z", out={"seq": 2}),
    ])
    fb = _make_bundle(trace_id="e" * 32, spans=[
        _span("3" * 16, "worker", "tool", started_at="2026-12-01T10:00:00Z", out={"seq": 1}),
        _span("4" * 16, "worker", "tool", started_at="2026-12-01T10:00:01Z", out={"seq": 9}),
    ])
    fifo = MOD.compare_bundles(fa, fb)
    assert fifo["alignment_strategy"] == "fifo_type_name"
    assert fifo["summary"]["matched_spans"] == 2
    assert fifo["summary"]["changed_spans"] == 1


def test_markdown_and_standalone_temp_execution(tmp_path: Path) -> None:
    isolated_dir = tmp_path / "isolated"
    isolated_dir.mkdir()
    isolated_script = isolated_dir / "analyze_bundle.py"
    shutil.copy2(SCRIPT, isolated_script)

    bundle_path = tmp_path / "bundle.json"
    b = _make_bundle(
        status="error",
        spans=[
            _span("1" * 16, "lookup", "tool", status="error", inp={"id": "C1"},
                  error={"type": "KeyError", "message": "C1"}),
        ],
    )
    bundle_path.write_text(json.dumps(b), encoding="utf-8")

    # Verify zero third-party imports in isolated execution using python -I (isolated mode).
    code = (
        f"import runpy, sys\n"
        f"sys.argv = [{str(isolated_script)!r}, {str(bundle_path)!r}, "
        "'--format', 'markdown', '--now', '2026-12-01T10:05:00Z']\n"
        "try:\n"
        f"    runpy.run_path({str(isolated_script)!r}, run_name='__main__')\n"
        "except SystemExit as e:\n"
        "    assert e.code == 0\n"
        "for bad in ('tracenest', 'sqlalchemy', 'fastapi', 'pydantic', 'httpx'):\n"
        "    assert bad not in sys.modules, f'Unexpected import: {bad}'\n"
    )
    res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    assert "# TraceHarbor Forensics Report: demo-workflow" in res.stdout
    assert "### Observed Evidence" in res.stdout
    assert "### Likely Explanations" in res.stdout
    assert "### Unknown or Unverified" in res.stdout

    # Compare CLI mode from isolated script.
    res_cmp = subprocess.run(
        [sys.executable, "-I", str(isolated_script), "--compare", str(bundle_path), str(bundle_path), "--format", "markdown"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "# TraceHarbor Bundle Comparison" in res_cmp.stdout
