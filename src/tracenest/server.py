"""Server lifecycle: preflight checks, PID file management, run/stop/status."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tracenest._version import __version__
from tracenest.config import Settings
from tracenest.logging import configure_logging
from tracenest.storage.database import sqlite_integrity_problem


class ServerError(Exception):
    """User-actionable server start/stop problem."""


def port_in_use(host: str, port: int) -> bool:
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "") else host  # noqa: S104
    try:
        with socket.socket(socket.AF_INET6 if ":" in probe_host else socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            return s.connect_ex((probe_host, port)) == 0
    except OSError:
        return False


def probe_health(host: str, port: int, timeout: float = 1.0) -> dict[str, Any] | None:
    """Return /health JSON if a *TraceHarbor* server answers there, else None."""
    h = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host  # noqa: S104
    h = f"[{h}]" if ":" in h else h
    try:
        with urllib.request.urlopen(f"http://{h}:{port}/health", timeout=timeout) as r:  # noqa: S310
            data = json.loads(r.read(65536))
        return data if isinstance(data, dict) and data.get("service") == "tracenest" else None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return None


def read_pid_file(settings: Settings) -> dict[str, Any] | None:
    try:
        data = json.loads(settings.pid_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("pid"), int) else None
    except (OSError, ValueError):
        return None


def write_pid_file(settings: Settings, token: str) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    info = {"pid": os.getpid(), "host": settings.host, "port": settings.port, "token": token,
            "started_at": datetime.now(UTC).isoformat(), "version": __version__}
    tmp = settings.pid_file.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.replace(tmp, settings.pid_file)


def running_instance(settings: Settings) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(pid_info, health) for the managed server, removing stale PID files."""
    info = read_pid_file(settings)
    if info is None:
        return None
    health = probe_health(info.get("host", settings.host), int(info.get("port", settings.port)))
    if health and health.get("pid") == info["pid"]:
        return info, health
    settings.pid_file.unlink(missing_ok=True)  # stale: process gone or port reused by something else
    return None


def preflight(settings: Settings) -> None:
    if not settings.is_local_bind and not settings.allow_remote:
        raise ServerError(
            f"Refusing to bind to non-local address '{settings.host}'. TraceHarbor listens on localhost "
            "by default. Pass --allow-remote to expose it (API keys are then required)."
        )
    run = running_instance(settings)
    if run:
        raise ServerError(f"TraceHarbor is already running (pid {run[0]['pid']}) at {settings.url}")
    if port_in_use(settings.host, settings.port):
        other = probe_health(settings.host, settings.port)
        who = "another TraceHarbor instance (different data dir)" if other else "another program"
        raise ServerError(
            f"Port {settings.port} is already in use by {who}. Choose another port with --port, "
            "or stop the other process."
        )
    if settings.is_sqlite:
        problem = sqlite_integrity_problem(settings.data_dir / "tracenest.db")
        if problem:
            raise ServerError(
                f"The database at {settings.data_dir / 'tracenest.db'} is corrupt ({problem}). "
                "Run `tracenest doctor`, restore a backup, or move the file aside to start fresh."
            )
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        probe = settings.data_dir / ".write-test"
        probe.write_text("ok")
        probe.unlink()
    except OSError as exc:
        raise ServerError(f"Data directory {settings.data_dir} is not writable: {exc}") from exc


def _open_browser_when_ready(settings: Settings) -> None:
    def run() -> None:
        for _ in range(100):
            if probe_health(settings.host, settings.port, 0.5):
                with contextlib.suppress(Exception):
                    webbrowser.open(settings.url)
                return
            time.sleep(0.15)

    threading.Thread(target=run, daemon=True).start()


def security_warnings(settings: Settings) -> list[str]:
    """Configuration combinations that expose data without protection."""
    if not settings.is_local_bind and not settings.auth_required:
        return [f"WARNING: listening on {settings.host} with authentication disabled "
                "(require_auth=false): anyone who can reach this port can read and delete all data."]
    return []


def banner(settings: Settings) -> str:
    return (
        "\nTraceHarbor is running!\n\n"
        f"Dashboard: {settings.url}\n"
        f"Project: {settings.default_project}\n"
        f"Storage: {settings.data_dir}\n"
    )


def serve(settings: Settings, *, open_browser: bool) -> None:
    import uvicorn

    from tracenest.api.app import create_app, new_shutdown_token

    preflight(settings)
    configure_logging(settings.log_level, settings.log_format)
    token = new_shutdown_token()
    app = create_app(settings, shutdown_token=token)
    config = uvicorn.Config(app, host=settings.host, port=settings.port, log_config=None,
                            access_log=False, timeout_graceful_shutdown=3, lifespan="on")
    server = uvicorn.Server(config)
    app.state.server = server
    write_pid_file(settings, token)
    for warning in security_warnings(settings):
        print(warning, flush=True)  # noqa: T201
    print(banner(settings) + "\nPress CTRL+C to stop.\n", flush=True)  # noqa: T201
    if open_browser:
        _open_browser_when_ready(settings)
    try:
        server.run()
    finally:
        info = read_pid_file(settings)
        if info and info.get("pid") == os.getpid():
            settings.pid_file.unlink(missing_ok=True)
    if getattr(server, "started", True) is False:
        raise ServerError("The server failed to start; see the log output above.")


def stop(settings: Settings, *, force: bool = False, timeout: float = 10.0) -> str:
    """Stop the managed server. Returns a human-readable result."""
    info = read_pid_file(settings)
    if info is None:
        other = probe_health(settings.host, settings.port)
        if other:
            raise ServerError(
                f"A TraceHarbor server (pid {other.get('pid')}) answers on port {settings.port} but was not "
                "started by `tracenest start` for this data directory. Stop it with CTRL+C in its terminal."
            )
        return "TraceHarbor is not running."
    host, port = info.get("host", settings.host), int(info.get("port", settings.port))
    health = probe_health(host, port)
    if not health or health.get("pid") != info["pid"]:
        settings.pid_file.unlink(missing_ok=True)
        return "TraceHarbor is not running (removed a stale PID file)."
    # Graceful, authenticated HTTP shutdown (works on every OS, can't hit unrelated processes).
    h = f"[{host}]" if ":" in host else ("127.0.0.1" if host in ("0.0.0.0",) else host)  # noqa: S104
    req = urllib.request.Request(f"http://{h}:{port}/api/v1/admin/shutdown", method="POST",  # noqa: S310
                                 headers={"X-TraceNest-Token": str(info.get("token", ""))})
    try:
        urllib.request.urlopen(req, timeout=3).read()  # noqa: S310
    except (urllib.error.URLError, OSError):
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not probe_health(host, port, 0.3):
            settings.pid_file.unlink(missing_ok=True)
            return f"TraceHarbor stopped (pid {info['pid']})."
        time.sleep(0.2)
    if force:
        again = probe_health(host, port)
        if again and again.get("pid") == info["pid"]:  # re-verify identity before signalling
            os.kill(info["pid"], signal.SIGTERM)
            settings.pid_file.unlink(missing_ok=True)
            return f"TraceHarbor force-stopped (pid {info['pid']})."
    raise ServerError("TraceHarbor did not stop in time. Retry with `tracenest stop --force`.")


def disk_free_mb(path: Path) -> float:
    target = path if path.exists() else path.parent
    return shutil.disk_usage(target).free / (1024 * 1024)
