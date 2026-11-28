# Changelog

All notable changes to TraceNest are documented here.

## [0.3.0] — 2024-Q4

### Added
- **Analytics API**: overview, timeseries, tools, models, agents, facets endpoints under `/api/v1/stats/`.
- **Execution Graph**: React Flow-based directed graph view of agent/tool/model spans.
- **Timeline View**: horizontal span timeline with per-span duration bars.
- **Tool Inspector**: per-tool invocation counts, error rates, latency, and schema inference.
- **Analytics Screen**: time-series charts, model/tool breakdowns, agent statistics (Recharts).
- **Settings Screen**: redaction patterns and retention period configuration via PATCH API.
- **Environment Filter**: filter traces and analytics by environment label.
- **Frontend test suite**: 26 Vitest + React Testing Library tests covering list, detail, filters, settings.

### Fixed
- All 11 mypy type errors in `src/tracenest/core/analytics.py` corrected using proper `Any`-typed
  SQLAlchemy helper functions and an explicit null-guard in `_db_percentile`.
- `PROJECT_STATUS.md` updated to reflect actual 0.3.0 state (was stale at 0.2.0).
- `CHANGELOG.md` rewritten with accurate release notes.

### Not Yet Implemented (see PROJECT_STATUS.md)
- Replay engine and Replay Lab UI (Phase B).
- Evaluation engine and Evaluation Studio UI (Phase C).
- OTLP ingestion, LangGraph, LangChain, CrewAI integrations (Phase D).
- Docker, PostgreSQL support (Phase E).

## [0.2.0] — 2024-Q3

### Added
- Python SDK: sync/async/generator decorators, context propagation, batching, retry, offline buffer, redaction, sampling.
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
