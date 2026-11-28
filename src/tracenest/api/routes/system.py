from __future__ import annotations

import hmac
import os

from fastapi import APIRouter, Header, Request

from tracenest._version import __version__
from tracenest.api.errors import ApiError
from tracenest.storage.database import current_revision

router = APIRouter()


def _health(request: Request) -> dict[str, object]:
    st = request.app.state
    return {
        "status": "ok",
        "service": "tracenest",
        "version": __version__,
        "pid": os.getpid(),
        "schema_revision": current_revision(st.db.engine),
        "auth_required": st.settings.auth_required,
    }


@router.get("/health", tags=["system"])
def health_root(request: Request) -> dict[str, object]:
    return _health(request)


@router.get("/api/v1/health", tags=["system"])
def health(request: Request) -> dict[str, object]:
    return _health(request)


@router.get("/api/v1/version", tags=["system"])
def version() -> dict[str, str]:
    return {"version": __version__, "api": "v1", "event_schema": "1"}


@router.post("/api/v1/admin/shutdown", tags=["system"], include_in_schema=False)
def shutdown(request: Request, x_tracenest_token: str | None = Header(None)) -> dict[str, str]:
    """Graceful stop used by ``tracenest stop``. Requires the per-run secret token
    written (mode 0600) to the PID file, so unrelated callers cannot stop the server."""
    token = request.app.state.shutdown_token
    if not token or not x_tracenest_token or not hmac.compare_digest(token, x_tracenest_token):
        raise ApiError(403, "forbidden", "Invalid shutdown token")
    server = request.app.state.server
    if server is None:
        raise ApiError(409, "not_managed", "Server is not running under `tracenest start`")
    server.should_exit = True
    return {"status": "stopping"}
