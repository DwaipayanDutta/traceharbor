# TraceNest

**Observe. Debug. Replay. Evaluate.**
*The local-first debugging and replay workbench for AI agents.*

TraceNest captures what happened inside an AI agent run - nested spans, inputs, outputs, tools, models,
tokens, errors and stack traces - stores it **on your machine** (SQLite + local files) and shows it in a
browser UI. No cloud account, no API keys, no Docker, no Node.js needed to run it.

> **Status: v0.2.0 (alpha) - Phases 0-2 of the roadmap.** What works today is listed below; everything
> else is on the [roadmap](#roadmap) and is *not* implemented yet. See `PROJECT_STATUS.md`.

## What works today

- `pip install` + `tracenest start` -> local server + bundled React UI (trace list, span tree, span inspector, live updates via SSE)
- Python SDK (stdlib only): `init`, `@observe`, `trace()`, `start_span()`; sync + async + generators; nested and concurrent contexts
- Exceptions and stack traces recorded and re-raised unchanged; original return values never altered
- Bounded non-blocking queue, batching, retry with backoff, **offline buffering** when the server is down, `flush()` / `shutdown()`
- Head sampling, content-capture switches, key- and pattern-based **redaction** (client *and* server side)
- Optional token usage; cost is estimated **only** for models you price yourself
- REST API v1 (ingest, traces, spans, graph, timeline, projects, API keys, settings, export/import), OpenAPI at `/docs`
- Idempotent ingestion (stable event IDs), out-of-order tolerant, per-project isolation and API-key auth for exposed servers
- Execution graph endpoint built **only from observed** parent/link relationships
- Sanitized trace bundle export/import (`tracenest traces export/import`) - treated as untrusted data
- CLI: `start/stop/status/doctor/config/projects/traces/import/keys/version`

## Install and run

```bash
pip install tracenest          # from a built wheel today: pip install dist/tracenest-0.2.0-py3-none-any.whl
tracenest start                # opens http://127.0.0.1:7331
```

```
TraceNest is running!

Dashboard: http://127.0.0.1:7331
Project: default
Storage: ~/.tracenest/

Press CTRL+C to stop.
```

Options: `--host`, `--port`, `--data-dir`, `--no-browser`, `--detach` (background; stop with `tracenest stop`).

## Instrument an agent

```python
from tracenest import init, observe, trace, start_span

init(project="my-agent")            # endpoint defaults to http://127.0.0.1:7331

@observe(name="research_agent", span_type="agent")
def research_agent(query: str):
    return retrieve_documents(query)

with trace("research_workflow"):
    research_agent("AI observability")

with start_span("customer_lookup", span_type="tool") as span:
    span.set_attribute("tool.name", "customer_lookup")
    span.set_output(lookup_customer("C102"))
```

A runnable, key-free example is in `examples/basic-python/main.py`. See `docs/sdk.md`.

If the server is not running your agent is unaffected: events are buffered under `<data_dir>/sdk-buffer`
and delivered later. Check `tracenest.diagnostics()` for dropped/buffered counts.

## Privacy

- Binds to `127.0.0.1` by default; non-local binding requires `--allow-remote` **and** enables API-key auth.
- Data lives in `~/.tracenest/` (`tracenest.db`, `artifacts/`, `config.json`). Payloads are stored as gzip artifacts with SHA-256 checksums.
- TraceNest sends **no telemetry** anywhere and needs no external service.
- Redaction (on by default) masks sensitive keys (`password`, `api_key`, `authorization`, ...) and secret-looking values (`sk-...`, AWS keys, JWTs, bearer tokens, private keys). It is best-effort: review `docs/security.md`.

## Tracing vs. replay (important)

Today TraceNest does **collection and inspection** only. Replay modes (playback, deterministic, branch) are
designed in `docs/adr/0006-replay-safety.md` but **not implemented yet** (Phase 5). Nothing in the current UI or CLI re-executes your code or tools.

## Architecture (short)

Modular monolith: `sdk/` (stdlib) -> HTTP batch -> `api/` (FastAPI) -> `core/` (ingestion, queries, graph, bundles; framework-free) -> `storage/` (SQLAlchemy 2 + Alembic, SQLite default) + `artifacts/`. Details: `docs/architecture.md`.

## Development

```bash
uv sync --group dev        # or: pip install -e . pytest pytest-asyncio httpx ruff mypy build
pytest                     # unit, sdk, api, security, integration
ruff check src tests && mypy src
cd frontend && npm install && npm run build   # writes into src/tracenest/web/dist
python scripts/verify_wheel.py                # build + fresh-venv install + end-to-end check
```

## Roadmap

| Phase | Scope | State |
|---|---|---|
| 0-1 | Package, CLI, server, SQLite, migrations, bundled UI | done |
| 2 | SDK + ingestion | done |
| 3 | Full workbench: overview, graph view (React Flow), timeline, tool inspector, filters | next |
| 4 | LangGraph integration + multi-agent failure demo | planned |
| 5 | Replay (playback, deterministic, branch), diff | planned |
| 6 | Evaluations, datasets, experiments | planned |
| 7 | LangChain, CrewAI, OTLP, Docker, release hardening | planned |

Not yet verified: Windows and macOS installs (CI matrix is configured but has not been run), PostgreSQL backend.

## License

MIT
