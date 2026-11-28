# PROJECT_STATUS

Version **0.3.0** — Phases 0–3 implemented and verified.

## Completed

### Phase 0 — Foundation
- Repository layout, `pyproject.toml` (hatchling), ADRs 0001–0007, CI workflow definitions.
- Alembic baseline migration with full schema (traces, spans, projects, environments, artifacts, replay_sessions, evaluations, datasets, experiments, evaluation_results).
- Event schema v1, frontend scaffold.

### Phase 1 — Server and CLI
- `tracenest start/stop/doctor` CLI commands.
- FastAPI server with SQLite (WAL mode), Alembic migrations, bundled UI.
- PID management, clean shutdown, wheel verification script.

### Phase 2 — SDK and Ingestion
- Python SDK: sync/async/generator context managers, context propagation, batching, retry, offline buffer, redaction, sampling.
- Ingestion API (`POST /api/v1/ingest`), trace and span persistence.
- SSE live-update stream, API-key authentication, export/import endpoints.
- Security: path-traversal guards, payload size limits, no authorization header logging.

### Phase 3 — Analytics and UI
- Overview, timeseries, tools, models, agents, facets analytics endpoints (`/api/v1/stats/*`).
- React frontend: Overview dashboard, Trace Explorer (list/detail/span tree), Execution Graph (React Flow), Timeline, Tool Inspector, Analytics (Recharts), Settings, Environment filter.
- Vitest + React Testing Library: 26 tests passing.

## Verified (Windows 11, Python 3.12.x)

| Check | Result |
|---|---|
| `pytest` | **66 passed**, 1 warning |
| `ruff check src tests` | **clean** |
| `mypy src` | **clean** (0 errors) |
| `cd frontend && npm test -- --run` | **26 passed** |
| `cd frontend && npm run build` | **success** |

`uv.lock` is committed.

## Database Schema

The following tables exist in the schema but have **no engine, API routes, or UI** yet:
- `replay_sessions` — Replay engine not implemented (Phase B).
- `evaluations`, `evaluation_datasets`, `dataset_items`, `experiments`, `evaluation_results` — Evaluation engine not implemented (Phase C).

## NOT Implemented / NOT Verified

### Engines
- Replay engine (playback, branch replay, diff, cancellation).
- Evaluation engine (evaluators, datasets, experiments, scoring).

### Integrations
- LangGraph integration (`[langgraph]` extra) — package extra declared but not coded.
- LangChain callback handler (`[langchain]` extra) — package extra declared but not coded.
- CrewAI integration (`[crewai]` extra) — package extra declared but not coded.
- OpenAI Agents SDK integration — not started.
- OTLP/OpenTelemetry HTTP ingestion endpoint — not started.

### Infrastructure
- Docker (`Dockerfile`, `docker-compose.yml`) — not started.
- PostgreSQL support (`[postgres]` extra declared; psycopg listed but not wired) — schema uses SQLite dialect; Postgres path untested.

### Testing
- Python 3.11 / 3.13 matrix — not verified.
- macOS / Linux CI matrix — not run.
- Playwright e2e tests — not written.
- Wheel install smoke test on a clean environment — not automated.
- PostgreSQL integration tests — not written.

### UI
- Replay Lab screen — no non-functional controls.
- Evaluation Studio screen — no non-functional controls.
- Full Settings and diagnostics screens — partial (redaction + retention only).

## Known Limitations

- `@observe` on generators holds the span open until the generator is exhausted; threads need explicit context propagation (documented in docs/sdk.md).
- Trace deletion and admin APIs are local-admin only (project API keys cannot delete).
- `SADeprecationWarning` for `httpx`/`starlette.testclient` in test runner — cosmetic only, does not affect results.

## Next Actions (Phase B — Replay Engine)

1. Implement `src/tracenest/core/replay.py` — playback, branch replay, diff engine.
2. Add Pydantic schemas for replay in `src/tracenest/schemas/`.
3. Add API routes: `POST/GET /api/v1/replays`, `GET /api/v1/replays/{id}`, `GET /api/v1/replays/{id}/diff`, `POST /api/v1/replays/{id}/cancel`.
4. Add replay tests (playback, missing fixtures, branch replay, source immutability, cancellation, blocked external tools).
5. Add Replay Lab UI page.
6. Update PROJECT_STATUS.md and CHANGELOG.md with verified results.
