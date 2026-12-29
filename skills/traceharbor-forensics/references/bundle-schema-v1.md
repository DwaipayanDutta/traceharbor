# TraceHarbor Bundle Format (`tracenest.bundle` v1)

Verified against `src/tracenest/core/bundle.py`, `src/tracenest/core/diagnostics.py`, `src/tracenest/core/compare.py`, `src/tracenest/core/ingestion.py`, `src/tracenest/core/serialization.py`, and `src/tracenest/artifacts/store.py`.

## Top-Level Bundle JSON Structure

```json
{
  "format": "tracenest.bundle",
  "version": 1,
  "exported_by": "tracenest 0.4.0",
  "sanitized": true,
  "project": "demo-agent",
  "trace": {
    "id": "32-char-or-8..64-id",
    "name": "research_workflow",
    "status": "ok | error | running | cancelled",
    "started_at": "2026-12-01T10:00:00+00:00",
    "ended_at": "2026-12-01T10:00:00.320000+00:00",
    "duration_ms": 320.0,
    "metadata": {},
    "tags": []
  },
  "spans": [
    {
      "id": "16-char-or-8..64-id",
      "parent_span_id": null,
      "name": "llm_call",
      "span_type": "llm",
      "status": "ok | error | running | cancelled",
      "started_at": "2026-12-01T10:00:00.050000+00:00",
      "ended_at": "2026-12-01T10:00:00.250000+00:00",
      "duration_ms": 200.0,
      "attributes": {
        "llm.model": "example-model",
        "llm.usage.total_tokens": 20,
        "cost.estimated_usd": 0.000028
      },
      "input": {},
      "output": {},
      "error": null,
      "events": [
        { "type": "retry", "payload": { "attempt": 1 }, "timestamp": "2026-12-01T10:00:00.100000+00:00" }
      ]
    }
  ]
}
```

## What Is NOT Exported in v1 Bundles

- `trace.environment`
- Precomputed trace aggregates (`span_count`, `error_count`, `total_tokens`, `cost_usd`) — `analyze_bundle.py` recomputes them from `spans` (returning `null`, never `0`, when no span reports tokens or cost)
- `Artifact.checksum` — SHA-256 checksums of stored artifact bytes are not included in exported bundles
- Distinction between an **absent** `input_reference` and an explicit JSON `null` input (both export as `"input": null`)
- Precomputed server diagnostics

## Diagnostic Semantics & Checksum Modes

- **Span categories:**
  - `llm`: `span_type` in `{"llm", "model", "chat", "completion"}` or `"llm.model"` in `attributes`
  - `tool`: `span_type` in `{"tool", "tool_call"}` or `"tool.name"` in `attributes`
  - `retriever`: `span_type` in `{"retriever", "retrieval"}`
  - `other`: all remaining spans (only leaf `other` spans contribute to `other_ms`)
- **Time breakdown:** `orchestration_ms = max(0, trace_duration_ms - active_ms)`. If concurrent/overlapping child spans cause `active_ms > trace_duration_ms`, `orchestration_ms` clamps to `0` and `overlapping_children_detected` is set to `true`.
- **Slowest span:** slowest leaf span (falls back to all spans if none are leaves).
- **Failure origin (heuristic):** earliest error span (ordered by `(started_at, id)`) whose `id` is not referenced as `parent_span_id` by another error span. Not a confirmed root cause.
- **Repeated-call / loop detection:** grouped by `(span_type, name)`, minimum group size `3`:
  - `identical_input_loop`: `>= 2` spans share the same non-null, non-truncated input hash
  - `repeated_calls`: operational (`llm`/`tool`/`retriever`) group `>= 4`, or other group `>= 5`
- **Checksum modes (`--checksum-mode`):**
  - `canonical` (**default**): `json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)` — treats dicts with identical keys/values in different insertion orders as identical.
  - `legacy`: omits `sort_keys=True` to match the current TraceHarbor backend storage hash (`src/tracenest/core/serialization.py:dumps`).
- **Truncated inputs:** Payloads matching `{"_truncated": true, "original_bytes": ..., "preview": ...}` are excluded from identical-input hashing and emit a `truncated_inputs` warning.
- **Sanitized bundles:** When `"sanitized": true`, matching repeated inputs containing `"[REDACTED]"` trigger a `sanitized_loop_uncertainty` warning because distinct secrets may collide after redaction.
- **Stale running:** Warns when `trace.status == "running"` and `(evaluated_at - trace.started_at) > 1 hour`. Pass `--now <ISO-8601>` for deterministic evaluation.

## Comparison Alignment (`--compare`)

Mirrors `src/tracenest/core/compare.py::_align_spans()`:
1. Provenance matching via `attributes["replay.source_span_id"]` (B → A first, else A → B).
2. FIFO bucket fallback keyed by `(span_type, name)`.
3. Structural equality (`!=`) for input/output changes and bounded unified diffs (`sort_keys=True, indent=2, max_lines=160`).
