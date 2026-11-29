# Changelog

All notable changes to TraceHarbor are documented here.

## [0.3.0] — 2026-Q4

### Added (Phase C — Evaluation Engine)
- **Evaluation engine** with 10 evaluator types: exact_match, contains, regex, json_schema,
  required_fields, numeric_threshold, latency_threshold, tool_call_correctness, custom_python
  (disabled), llm_judge.
- **Evaluator config validation** at creation time: required fields checked per evaluator type;
  invalid config rejected with 422 before any experiment runs.
- **Dataset API**: create, list, get, add items, delete (`/api/v1/datasets`).
- **Evaluator CRUD API** (`/api/v1/evaluations`).
- **Experiment API**: create-and-run, list, get with full results and summary
  (`/api/v1/experiments`).
- **Evaluation Studio UI** page in the React frontend.
- 22 evaluation-specific tests.

### Security (Phase C)
- `custom_python` evaluator is **disabled**. `exec()` with restricted `__builtins__` is not a
  security sandbox. The evaluator returns an explicit error until process-level isolation
  (separate process, time/memory/filesystem/network limits) is implemented.
- `llm_judge` only calls a local Ollama endpoint; no cloud APIs; unavailability returns a
  neutral score, not a falsely-passing result.

### Added (Phase B — Replay Engine)
- **Playback mode**: read-only reconstruction of execution timeline from persisted spans and
  artifacts. Safety notice embedded in every result. External spans flagged but not re-run.
- **Branch mode**: span-level overrides applied to a copy of the source trace. Source trace
  never modified. Provenance (source trace/span IDs) recorded in branch span attributes.
- **Deterministic mode**: blocked by default with a clear error message.
- **Replay API routes**: `POST/GET /api/v1/replays`, `GET /api/v1/replays/{id}`,
  `GET /api/v1/replays/{id}/diff`, `POST /api/v1/replays/{id}/cancel`.
- **Replay Lab UI** page in the React frontend.
- **Alembic migration 0002**: `replay_columns` — added `mode`, `replay_trace_id`,
  `result`, `error_message`, `completed_at` to `replay_sessions`.
- 17 replay-specific tests (playback, branch, deterministic blocked, cancel, diff, isolation).

### Fixed (Phase A — Mypy Baseline)
- All 11 mypy type errors in `src/tracenest/core/analytics.py` corrected.
- Established clean mypy baseline: 0 errors across 54 source files.

### Added (Phase 3 — Analytics and UI)
- **Analytics API**: overview, timeseries, tools, models, agents, facets endpoints under
  `/api/v1/stats/`.
- **Execution Graph**: React Flow-based directed graph view of agent/tool/model spans.
- **Timeline View**: horizontal span timeline with per-span duration bars.
- **Tool Inspector**: per-tool invocation counts, error rates, latency, schema inference.
- **Analytics Screen**: time-series charts, model/tool breakdowns, agent statistics (Recharts).
- **Settings Screen**: redaction patterns and retention period configuration via PATCH API.
- **Environment Filter**: filter traces and analytics by environment label.
- **Frontend test suite**: 26 Vitest + React Testing Library tests.

## [0.2.0] — 2024-Q3

### Added
- Python SDK: sync/async/generator decorators, context propagation, batching, retry, offline
  buffer, redaction, sampling.
- Ingestion API (`POST /api/v1/ingest`), trace and span persistence with SQLite WAL.
- SSE live-update stream.
- API-key authentication, per-project isolation.
- Export/import endpoints.
- Security: path-traversal guards, payload size limits, no authorization header logging.

## [0.1.0] — 2024-Q2

### Added
- Package, CLI (`tracenest start/stop/doctor`), and local FastAPI server foundation.
- SQLite database with Alembic migrations.
- Hatchling-based wheel build with bundled UI assets.
- Full database schema including forward-declared tables for replay and evaluation.
