# Contributing

1. `uv sync --group dev` (or `pip install -e .` plus the dev tools in `pyproject.toml`).
2. `pytest`, `ruff check src tests`, `mypy src` must pass.
3. Frontend: `cd frontend && npm install && npm run build` (commit the rebuilt `src/tracenest/web/dist`).
4. Keep the SDK dependency-free (stdlib only), keep `core/` independent of FastAPI, add tests for every change, never add mandatory cloud/paid dependencies, and never claim features that are not implemented.
5. Record significant decisions as an ADR in `docs/adr/`.
