"""Regression tests for the 0.4.0 engineering audit: SDK transport."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tracenest.sdk.transport import Transport


class _Server:
    """Tiny ingest stand-in; rejects bodies above ``limit`` with 413 like the real server."""

    def __init__(self, limit: int = 10**9, redirect_to: str | None = None) -> None:
        outer = self
        self.limit, self.received, self.headers_seen, self.requests = limit, [], [], 0
        self.redirect_to = redirect_to

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n)
                outer.requests += 1
                outer.headers_seen.append(dict(self.headers))
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if n > outer.limit:
                    self.send_response(413)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                outer.received.extend(json.loads(body)["events"])
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST  # noqa: N815  (a redirected POST is re-issued as GET by urllib)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _event(i: int, size: int = 600) -> dict:
    return {"event_id": f"ev{i:010d}", "type": "span.event", "trace_id": "trace0001", "span_id": "span0001",
            "timestamp": "2026-01-01T00:00:00Z", "data": {"name": "e", "payload": {"blob": "x" * size}}}


def _transport(url: str, tmp_path, **kw) -> Transport:
    kw.setdefault("flush_interval", 0.05)
    kw.setdefault("timeout", 2.0)
    return Transport(endpoint=url, project="p", environment=None, buffer_dir=tmp_path / "buf",
                     max_retries=0, **kw)


def test_th013_oversized_batch_is_split_instead_of_dropped(tmp_path) -> None:
    srv = _Server(limit=3000)
    t = _transport(srv.url, tmp_path, batch_size=10)
    try:
        for i in range(10):  # one batch of ~6.5 KB > 3 KB server limit
            t.enqueue(_event(i))
        assert t.flush(10.0)
        stats = t.stats()
        assert stats["dropped_rejected"] == 0, stats
        assert stats["sent"] == 10
        assert sorted(e["event_id"] for e in srv.received) == [f"ev{i:010d}" for i in range(10)]
    finally:
        t.shutdown(1.0)
        srv.close()


def test_th013_single_event_larger_than_limit_is_dropped_and_counted(tmp_path) -> None:
    srv = _Server(limit=1000)
    t = _transport(srv.url, tmp_path, batch_size=10)
    try:
        t.enqueue(_event(0, size=5000))
        t.enqueue(_event(1, size=10))
        assert t.flush(10.0)
        stats = t.stats()
        assert stats["dropped_rejected"] == 1 and stats["sent"] == 1
        assert [e["event_id"] for e in srv.received] == ["ev0000000001"]
    finally:
        t.shutdown(1.0)
        srv.close()


def test_th014_flush_is_not_poisoned_by_enqueue_bookkeeping_race(tmp_path) -> None:
    # Closed port -> the worker finishes (buffers) the batch almost immediately.
    # Use timeout=0.2 so the connection failure is fast on all platforms.
    t = _transport("http://127.0.0.1:9", tmp_path, batch_size=1, timeout=0.2)
    real_put = t._q.put_nowait

    def slow_put(item):
        real_put(item)
        deadline = time.monotonic() + 3
        while not t._q.empty() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.5)  # worker has fully processed the item before enqueue() continues

    t._q.put_nowait = slow_put  # type: ignore[method-assign]
    try:
        t.enqueue(_event(0))
        assert t.flush(1.0) is True
        assert t._pending == 0
    finally:
        t.shutdown(1.0)


def test_th015_api_key_is_not_forwarded_on_redirect(tmp_path) -> None:
    target = _Server()
    redirector = _Server(redirect_to=target.url + "/elsewhere")
    t = _transport(redirector.url, tmp_path, batch_size=1, api_key="tn_secret_key_value")
    try:
        t.enqueue(_event(0))
        t.flush(5.0)
        assert redirector.requests >= 1
        assert redirector.headers_seen[0].get("Authorization") == "Bearer tn_secret_key_value"
        assert all("Authorization" not in h for h in target.headers_seen), target.headers_seen
    finally:
        t.shutdown(1.0)
        redirector.close()
        target.close()
