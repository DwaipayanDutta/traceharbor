# PROJECT_STATUS

Version **0.3.0** — Phases 0–3, A, B, C implemented and verified.

## Completed

### Phase 0 — Foundation
- Repository layout, `pyproject.toml` (hatchling), ADRs 0001–0007, CI workflow definitions.
- Alembic baseline migration with full schema (traces, spans, projects, environments, artifacts,
  replay_sessions, evaluations, evaluation_datasets, dataset_items, experiments, evaluation_results).
- Event schema v1, frontend scaffold.

### Phase 1 — Server and CLI
- `tracenest start/stop/doctor` CLI commands.
- FastAPI server with SQLite (WAL mode), Alembic migrations, bundled UI.
- PID management, clean shutdown, wheel verification script.

### Phase 2 — SDK and Ingestion
- Python SDK: sync/async/generator context managers, context propagation, batching, retry,
  offline buffer, redaction, sampling.
- Ingestion API (`POST /api/v1/ingest`), trace and span persistence.
- SSE live-update stream, API-key authentication, export/import endpoints.
- Security: path-traversal guards, payload size limits, no authorization header logging.

### Phase 3 — Analytics and UI
- Overview, timeseries, tools, models, agents, facets analytics endpoints (`/api/v1/stats/*`).
- React frontend: Overview dashboard, Trace Explorer (list/detail/span tree), Execution Graph
  (React Flow), Timeline, Tool Inspector, Analytics (Recharts), Settings, Environment filter.
- Vitest + React Testing Library: 26 tests passing.

### Phase A — Mypy Baseline Repair
- Fixed 11 mypy type errors in `src/tracenest/core/analytics.py`.
- Established clean mypy baseline (0 errors, 54 source files).

### Phase B — Replay Engine
- **Playback mode**: read-only reconstruction of execution timeline from persisted spans and
  artifacts. No application code is executed. No external calls.
- **Branch mode**: apply span-level input/output/response overrides; create a new branch trace.
  Source trace is never modified. Original span data is preserved; overrides are written as new
  branch-trace artifacts with provenance recorded.
- **Deterministic mode**: explicitly blocked with a clear error. Requires process-level fixture
  configuration and `external_execution: true`. Not yet implemented.
- **Cancellation**: replay executes synchronously in the POST handler; there is no async cancel
  path. Completed replays return 409 on cancel attempts, which is the documented behavior.
- API routes: `POST /api/v1/replays`, `GET /api/v1/replays`, `GET /api/v1/replays/{id}`,
  `GET /api/v1/replays/{id}/diff`, `POST /api/v1/replays/{id}/cancel`.
- Replay Lab UI page (ReplayLab) in frontend.
- 17 replay-specific tests (playback, branch, deterministic blocked, cancel, diff, isolation).

### Phase C — Evaluation Engine
- **10 evaluator types**: exact_match, contains, regex, json_schema, required_fields,
  numeric_threshold, latency_threshold, tool_call_correctness, custom_python (disabled),
  llm_judge.
- **custom_python**: disabled with an explicit error. Restricted `__builtins__` alone is not a
  security sandbox. This evaluator requires process-level isolation (time, memory, filesystem,
  network) before it can be safely enabled.
- **llm_judge**: calls a local Ollama endpoint only (`http://localhost:11434`). No cloud APIs.
  Returns a neutral score (0.5, not passed) if Ollama is unavailable.
- **Config validation**: evaluator configuration is validated at creation time (required keys
  per type). Invalid config is rejected with 422 before any experiment is run.
- **Dataset API**: create, list, get, add items, delete. `version` column present; no
  version-based retrieval endpoint yet (documented as a known limitation).
- **Experiment API**: create-and-run, list, get with full results and pass-rate summary.
  Results persist; re-running an experiment creates a new record.
- API routes: `/api/v1/evaluations`, `/api/v1/datasets`, `/api/v1/experiments`.
- Evaluation Studio UI page (EvaluationStudio) in frontend.
- 22 evaluation-specific tests.

## Verified (Windows 11, Python 3.14.x)

| Check | Result |
|---|---|
| `pytest` | **105 passed**, 1 warning |
| `ruff check src tests` | **clean** |
| `mypy src` | **clean** (0 errors, 54 source files) |
| `cd frontend && npm test -- --run` | **26 passed** |
| `cd frontend && npm run build` | **success** |

`uv.lock` is committed.

## Replay — Accuracy Notes

| Mode | Behavior |
|---|---|
| `playback` | Read-only reconstruction from stored spans/artifacts. No code runs. |
| `branch` | Copies spans to a new trace; applies field overrides. No code runs. |
| `deterministic` | **Blocked** — not implemented. Returns explicit error on attempt. |

Branch replay copies spans and applies requested overrides as stored artifacts. It does **not**
re-execute application logic. Use it to inspect "what if the tool returned X" at the data
level, not to re-run inference or external calls.

## Known Limitations

- Deterministic replay (re-execution of application code against fixtures) is not implemented.
  The API returns a clear error when `mode=deterministic` is requested.
- `custom_python` evaluator is disabled until process-level execution isolation is implemented.
  Creating a `custom_python` evaluator is allowed; running it in an experiment returns a failed
  result with an explicit message.
- Dataset versioning: the `version` column exists in the schema, but there is no API endpoint
  to create or retrieve specific dataset versions. Version-based snapshot workflows are not
  yet supported.
- `SADeprecationWarning` for `httpx`/`starlette.testclient` in test runner — cosmetic only.
- Trace deletion and admin APIs are local-admin only (project API keys cannot delete).
- `@observe` on generators holds the span open until the generator is exhausted; threads need
  explicit context propagation (documented in `docs/sdk.md`).
- Python 3.11 / 3.12 / 3.13 matrix — not verified in CI (only 3.14 tested locally).
- macOS / Linux CI matrix — not run.
- Playwright e2e tests — not written.
- Wheel install smoke test on a clean environment — not automated.
- PostgreSQL support: extra declared; not wired or verified (see Phase 7).

## NOT Implemented / NOT Verified

### Integrations
- LangGraph integration (`[langgraph]` extra) — package extra declared; no code.
- LangChain callback handler (`[langchain]` extra) — package extra declared; no code.
- CrewAI integration (`[crewai]` extra) — package extra declared; no code.
- OpenAI Agents SDK integration — not started.
- OTLP/OpenTelemetry HTTP ingestion endpoint — not started.

### Infrastructure
- Docker (`Dockerfile`, `docker-compose.yml`) — not started.
- PostgreSQL support — schema uses SQLite dialect; Postgres path untested; `psycopg` listed
  but not wired.

### Testing
- Python 3.11 / 3.12 / 3.13 matrix — not verified.
- macOS / Linux CI matrix — not run.
- Playwright e2e tests — not written.
- Wheel install smoke test on a clean environment — not automated.
- PostgreSQL integration tests — not written.

## Next Actions (Phase 2 — LangGraph Integration)

1. Create `src/tracenest/integrations/langgraph/` with real node and model/tool instrumentation.
2. Add `examples/langgraph-multi-agent/` demo with Supervisor → Planner → … → Executor.
3. Keep LangGraph out of base dependencies (`[langgraph]` extra).
4. Add integration tests against a deterministic local graph.
5. Update PROJECT_STATUS.md with verified results.
