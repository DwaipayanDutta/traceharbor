# PROJECT_STATUS

Version 0.2.0 - **Phases 0, 1 and 2 complete.**

## Completed
- Phase 0: repo layout, pyproject (hatchling), Alembic baseline, event schema v1, ADRs 0001-0007, CI definitions, frontend scaffold.
- Phase 1: CLI, config, FastAPI server, SQLite (WAL), migrations, bundled UI, PID/stop/doctor, wheel verification script.
- Phase 2: SDK (sync/async/generators, context propagation, batching, retry, offline buffer, redaction, sampling), ingestion API, persistence, SSE, API-key auth, export/import.

## Verified (executed in the build container, Linux, Python 3.12)
- `pytest`: 58 tests passing (unit, sdk, api, security, integration, cli)
- `ruff check` clean, `mypy src` clean
- `scripts/verify_wheel.py`: wheel contains UI + migrations; fresh-venv install; `tracenest start --detach`; dashboard + JS/CSS served; SDK trace ingested; stop/restart preserves data.

## NOT verified
- Windows, macOS (CI matrix in `.github/workflows/ci.yml` not yet run)
- Python 3.11 / 3.13, PostgreSQL, browser-level UI tests (Playwright/Vitest not written)
- Performance targets, disk-full and DB-lock stress scenarios (code paths exist; not stress-tested)

## Known limitations
- UI is a minimal Phase-2 viewer (trace list, span tree, span detail). No graph canvas, analytics, tools, replay, evaluations, settings screens yet.
- Trace deletion and settings/admin APIs are local-admin only (project API keys cannot delete).
- `@observe` on generators holds the span open until the generator ends; threads need explicit context propagation (documented).
- No uv.lock committed (generate with `uv lock`).
- Docker files, LangGraph/LangChain/CrewAI/OTLP integrations not started.
- Replay/evaluation tables exist in the schema but are unused.

## Next actions (Phase 3)
1. Overview + analytics endpoints (aggregate queries) and screens.
2. React Flow execution graph + timeline using `/graph` and `/timeline`.
3. Tool inspector endpoint (group spans by `tool.name`), filter UI for model/tool/agent/tags/latency.
4. Vitest + React Testing Library; Playwright e2e.
5. Run CI matrix on Windows/macOS and fix findings.
