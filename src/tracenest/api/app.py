"""FastAPI application factory (REST API + bundled web UI)."""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from tracenest._version import __version__
from tracenest.api.bus import EventBus
from tracenest.api.errors import install_handlers
from tracenest.api.middleware import HostGuardMiddleware, RequestContextMiddleware
from tracenest.api.routes import (
    evaluations,
    ingest,
    projects,
    replays,
    settings,
    stats,
    stream,
    system,
    traces,
)
from tracenest.artifacts.store import ArtifactStore
from tracenest.config import Settings, load_settings
from tracenest.core.ingestion import IngestionService, get_or_create_project
from tracenest.core.tracing import prune_older_than
from tracenest.storage.database import Database

log = logging.getLogger("tracenest.api")

_FALLBACK = """<!doctype html><meta charset=utf-8><title>TraceHarbor</title>
<body style="font:16px system-ui;background:#0b0d10;color:#e6e8eb;padding:3rem">
<h1>TraceHarbor API is running</h1><p>The web UI bundle was not found in this installation.
The REST API is available at <a style=color:#7aa2f7 href=/docs>/docs</a>.</p></body>"""


def dist_dir() -> Path:
    """Locate bundled frontend assets relative to the installed package (not the CWD)."""
    return Path(str(resources.files("tracenest") / "web" / "dist"))


def create_app(settings: Settings | None = None, *, shutdown_token: str | None = None, server: object | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):  # type: ignore[no-untyped-def]
        db = Database(settings)
        artifacts = ArtifactStore(settings.artifacts_dir)
        app.state.settings = settings
        app.state.db = db
        app.state.artifacts = artifacts
        app.state.ingestion = IngestionService(db, artifacts, settings)
        app.state.bus = EventBus()
        app.state.shutdown_token = shutdown_token
        app.state.server = server or getattr(app.state, "server", None)
        with db.session() as s:
            get_or_create_project(s, settings.default_project, "Default project")
            if settings.retention_days:
                n = prune_older_than(s, artifacts, settings.retention_days)
                if n:
                    log.info("retention pruned traces", extra={"count": n})
        try:
            yield
        finally:
            app.state.bus.close()
            await asyncio.sleep(0)
            db.dispose()

    app = FastAPI(
        title="TraceHarbor API", version=__version__, lifespan=lifespan,
        description="Local-first observability and replay API for AI agents.",
        docs_url="/docs", redoc_url=None, openapi_url="/api/v1/openapi.json",
    )
    app.state.settings = settings
    app.add_middleware(HostGuardMiddleware, settings_getter=lambda: app.state.settings)
    app.add_middleware(RequestContextMiddleware, max_request_bytes_getter=lambda: settings.max_request_bytes)
    install_handlers(app)
    for r in (system.router, projects.router, ingest.router, traces.router, stats.router, settings_router(), stream.router, replays.router, evaluations.router):
        app.include_router(r)

    dist = dist_dir()
    index = dist / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):  # type: ignore[no-untyped-def]
        if full_path.startswith(("api/", "docs")) or full_path == "api":
            return JSONResponse({"error": {"code": "not_found", "message": "Not found",
                                           "request_id": None, "details": None}}, status_code=404)
        if full_path:
            try:
                candidate = (dist / full_path).resolve()
                if dist.resolve() in candidate.parents and candidate.is_file():
                    return FileResponse(candidate)
            except (OSError, ValueError):
                pass
        if index.is_file():
            return FileResponse(index)
        return HTMLResponse(_FALLBACK)

    return app


def settings_router():  # type: ignore[no-untyped-def]
    return settings.router


def new_shutdown_token() -> str:
    return secrets.token_urlsafe(24)
