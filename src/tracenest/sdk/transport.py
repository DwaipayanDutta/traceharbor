"""Non-blocking, bounded, batching transport with retry and offline buffering.

Design rules:
* ``enqueue`` never blocks and never raises; when the queue is full the event
  is dropped and counted (see ``stats``).
* All network and disk I/O happens on a daemon worker thread.
* Failed batches are persisted as JSON lines in ``buffer_dir`` and re-sent
  when the server becomes reachable again.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

log = logging.getLogger("tracenest.sdk")

SCHEMA_VERSION = "1"


class Transport:
    def __init__(
        self,
        *,
        endpoint: str,
        project: str,
        environment: str | None,
        api_key: str | None = None,
        sdk_version: str = "0",
        queue_size: int = 10_000,
        batch_size: int = 100,
        flush_interval: float = 1.0,
        max_retries: int = 3,
        timeout: float = 5.0,
        buffer_dir: Path | None = None,
        buffer_max_bytes: int = 50 * 1024 * 1024,
    ) -> None:
        if not endpoint.startswith(("http://", "https://")):
            raise ValueError("endpoint must start with http:// or https://")
        self.endpoint = endpoint.rstrip("/")
        self.project = project
        self.environment = environment
        self.api_key = api_key
        self.sdk_version = sdk_version
        self.queue_size = queue_size
        self.batch_size = max(1, batch_size)
        self.flush_interval = max(0.01, flush_interval)
        self.max_retries = max(0, max_retries)
        self.timeout = timeout
        self.buffer_dir = buffer_dir
        self.buffer_max_bytes = buffer_max_bytes

        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending = 0
        self._stats = {
            "enqueued": 0, "sent": 0, "dropped_queue_full": 0, "dropped_rejected": 0,
            "dropped_buffer_full": 0, "buffered_events": 0, "send_failures": 0,
        }  # fmt: skip
        self._last_error: str | None = None
        self._last_warn = 0.0
        self._next_attempt = 0.0
        self._backoff = 1.0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=queue_size)
        self._thread: threading.Thread | None = None
        self._pid = os.getpid()
        self._start_worker()

    # ------------------------------------------------------------------ public
    def enqueue(self, event: dict[str, Any]) -> bool:
        try:
            if self._pid != os.getpid():  # forked child: queue/thread are not inherited safely
                self._reset_after_fork()
            # Increment _pending BEFORE put_nowait to prevent a flush() race (TH-014):
            # if the worker drains the item before we increment, flush() would see
            # _pending==0 and return False even though the event was successfully sent.
            with self._cond:
                self._pending += 1
                self._stats["enqueued"] += 1
            try:
                self._q.put_nowait(event)
            except BaseException:
                with self._cond:
                    self._pending = max(0, self._pending - 1)
                    self._stats["enqueued"] = max(0, self._stats["enqueued"] - 1)
                    self._cond.notify_all()
                raise
        except queue.Full:
            with self._lock:
                self._stats["dropped_queue_full"] += 1
            self._warn("TraceHarbor queue is full; dropping telemetry (agent is unaffected)")
            return False
        except Exception:  # pragma: no cover - never propagate into user code
            return False
        return True

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until all queued events were sent or buffered. Returns True on success."""
        deadline = time.monotonic() + timeout
        self._wake.set()
        with self._cond:
            while self._pending > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._wake.set()
                self._cond.wait(min(remaining, 0.05))
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        self.flush(timeout)
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=max(0.1, timeout))
        # Anything still queued is persisted rather than lost.
        leftovers: list[dict[str, Any]] = []
        while True:
            try:
                leftovers.append(self._q.get_nowait())
            except queue.Empty:
                break
        if leftovers:
            self._buffer(leftovers)
            with self._cond:
                self._pending = max(0, self._pending - len(leftovers))
                self._cond.notify_all()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            out: dict[str, Any] = dict(self._stats)
            out["queue_depth"] = self._q.qsize()
            out["last_error"] = self._last_error
        out["buffered_batches_on_disk"] = len(self._buffer_files())
        return out

    # ----------------------------------------------------------------- worker
    def _start_worker(self) -> None:
        self._thread = threading.Thread(target=self._run, name="tracenest-transport", daemon=True)
        self._thread.start()

    def _reset_after_fork(self) -> None:
        self._pid = os.getpid()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending = 0
        self._q = queue.Queue(maxsize=self.queue_size)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._start_worker()

    def _run(self) -> None:
        while not self._stop.is_set():
            batch = self._collect()
            if not batch:
                continue
            try:
                self._process(batch)
            except Exception as exc:  # pragma: no cover - keep worker alive
                self._last_error = f"worker error: {exc!r}"
            finally:
                with self._cond:
                    self._pending = max(0, self._pending - len(batch))
                    self._cond.notify_all()

    def _collect(self) -> list[dict[str, Any]]:
        try:
            first = self._q.get(timeout=self.flush_interval)
        except queue.Empty:
            return []
        batch = [first]
        deadline = time.monotonic() + self.flush_interval
        while len(batch) < self.batch_size:
            try:
                batch.append(self._q.get_nowait())
                continue
            except queue.Empty:
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._wake.is_set() or self._stop.is_set():
                break
            self._wake.wait(min(remaining, 0.02))
        self._wake.clear()
        return batch

    def _process(self, batch: list[dict[str, Any]]) -> None:
        now = time.monotonic()
        if now < self._next_attempt:  # circuit open: don't hammer an unreachable server
            self._buffer(batch)
            return
        outcome = self._deliver(batch)
        if outcome == "ok":
            self._backoff = 1.0
            self._next_attempt = 0.0
            self._drain_buffer()
        elif outcome == "retry":
            self._next_attempt = time.monotonic() + self._backoff
            self._backoff = min(self._backoff * 2, 60.0)
            self._buffer(batch)
        # outcome == "drop": permanently rejected, already counted

    def _deliver(self, events: list[dict[str, Any]]) -> str:
        """Send a batch; if the server says too large, halve it until it fits (TH-013)."""
        outcome = self._send_with_retry(events)
        if outcome != "too_large":
            return outcome
        if len(events) == 1:
            # Cannot split further; count as dropped
            with self._lock:
                self._stats["dropped_rejected"] += 1
            return "drop"
        mid = len(events) // 2
        results = [self._deliver(events[:mid]), self._deliver(events[mid:])]
        if "retry" in results:
            return "retry"
        return "ok" if "ok" in results else "drop"

    def _payload(self, events: list[dict[str, Any]]) -> bytes:
        body = {
            "schema_version": SCHEMA_VERSION,
            "project": self.project,
            "environment": self.environment,
            "sdk": {"name": "tracenest-python", "version": self.sdk_version},
            "events": events,
        }
        return json.dumps(body, separators=(",", ":"), default=str).encode("utf-8")

    def _post(self, data: bytes) -> tuple[str, str | None]:
        """Return ('ok'|'retry'|'drop', error)."""
        req = urllib.request.Request(  # noqa: S310 - scheme validated in __init__
            f"{self.endpoint}/api/v1/ingest/events",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "tracenest-python"},
        )
        if self.api_key:
            req.add_unredirected_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
                resp.read()
                return "ok", None
        except urllib.error.HTTPError as exc:
            if exc.code in (408, 425, 429) or exc.code >= 500:
                return "retry", f"HTTP {exc.code}"
            if exc.code == 413:
                return "too_large", f"HTTP {exc.code}"
            return "drop", f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            return "retry", f"{type(exc).__name__}: {exc}"

    def _send_with_retry(self, events: list[dict[str, Any]]) -> str:
        data = self._payload(events)
        status, err = "retry", None
        for attempt in range(self.max_retries + 1):
            status, err = self._post(data)
            if status not in ("retry",):
                break
            if attempt < self.max_retries and not self._stop.is_set():
                time.sleep(min(0.2 * (2**attempt), 2.0))
        if status == "too_large":
            # Caller (_deliver) will split; nothing counted here yet
            return status
        with self._lock:
            if status == "ok":
                self._stats["sent"] += len(events)
            elif status == "drop":
                self._stats["dropped_rejected"] += len(events)
            else:
                self._stats["send_failures"] += 1
            if err:
                self._last_error = err
        if status == "drop":
            self._warn(f"TraceHarbor server rejected telemetry ({err}); dropped {len(events)} events")
        elif status == "retry":
            self._warn(f"TraceHarbor server unreachable ({err}); buffering telemetry offline")
        return status

    # ----------------------------------------------------------------- buffer
    def _buffer_files(self) -> list[Path]:
        if not self.buffer_dir or not self.buffer_dir.exists():
            return []
        try:
            return sorted(self.buffer_dir.glob("batch-*.jsonl"))
        except OSError:
            return []

    def _buffer(self, events: list[dict[str, Any]]) -> None:
        if not self.buffer_dir:
            with self._lock:
                self._stats["dropped_buffer_full"] += len(events)
            return
        try:
            self.buffer_dir.mkdir(parents=True, exist_ok=True)
            used = sum(p.stat().st_size for p in self._buffer_files())
            data = self._payload(events)
            if used + len(data) > self.buffer_max_bytes:
                with self._lock:
                    self._stats["dropped_buffer_full"] += len(events)
                self._warn("TraceHarbor offline buffer is full; dropping telemetry")
                return
            name = f"batch-{time.time_ns()}-{uuid.uuid4().hex[:8]}.jsonl"
            tmp = self.buffer_dir / (name + ".tmp")
            tmp.write_bytes(data + b"\n")
            os.replace(tmp, self.buffer_dir / name)
            with self._lock:
                self._stats["buffered_events"] += len(events)
        except OSError as exc:  # disk full, permissions, ...
            with self._lock:
                self._stats["dropped_buffer_full"] += len(events)
                self._last_error = f"buffer write failed: {exc}"
            self._warn(f"TraceHarbor could not write offline buffer: {exc}")

    def _drain_buffer(self, max_files: int = 20) -> None:
        for path in self._buffer_files()[:max_files]:
            try:
                data = path.read_bytes().strip()
                json.loads(data)
            except (OSError, ValueError):
                path.unlink(missing_ok=True)  # corrupt file: discard
                continue
            status, err = self._post(data)
            if status == "ok":
                path.unlink(missing_ok=True)
            elif status == "drop":
                path.unlink(missing_ok=True)
                with self._lock:
                    self._stats["dropped_rejected"] += 1
                    self._last_error = err
            else:
                with self._lock:
                    self._last_error = err
                return

    def _warn(self, msg: str) -> None:
        now = time.monotonic()
        if now - self._last_warn > 30:
            self._last_warn = now
            log.warning(msg)
