from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from tracenest.api.app import create_app
from tracenest.config import Settings, load_settings


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return load_settings(tmp_path / "data")


@pytest.fixture()
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as c:
        yield c


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServer:
    def __init__(self, settings: Settings, port: int | None = None) -> None:
        self.settings = settings
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=self.port,
                                                    log_level="warning", timeout_graceful_shutdown=1))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> LiveServer:
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("server did not start")

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture()
def live_server(settings: Settings) -> Iterator[LiveServer]:
    srv = LiveServer(settings).start()
    yield srv
    srv.stop()


def ev(event_id: str, type_: str, trace_id: str = "trace0001", span_id: str | None = None,
       ts: str = "2026-01-01T00:00:00Z", **data):
    return {"event_id": event_id, "type": type_, "trace_id": trace_id, "span_id": span_id, "timestamp": ts, "data": data}


def simple_trace(trace_id: str = "trace0001", prefix: str = "a") -> list[dict]:
    sid = f"{prefix}span0001"
    return [
        ev(f"{prefix}ev00001", "trace.start", trace_id, None, "2026-01-01T00:00:00Z", name="wf"),
        ev(f"{prefix}ev00002", "span.start", trace_id, sid, "2026-01-01T00:00:00Z", name="root", span_type="agent",
           input={"q": "hi", "api_key": "sk-abcdefghijklmnopqrstuvwxyz123"}),
        ev(f"{prefix}ev00003", "span.end", trace_id, sid, "2026-01-01T00:00:01Z", status="ok", duration_ms=1000,
           output={"a": 1}, attributes={"llm.model": "m1", "llm.usage.total_tokens": 10}),
        ev(f"{prefix}ev00004", "trace.end", trace_id, None, "2026-01-01T00:00:01Z", status="ok", duration_ms=1000),
    ]
