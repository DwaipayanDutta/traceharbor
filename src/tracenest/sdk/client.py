"""SDK client: configuration, global state and event emission."""

from __future__ import annotations

import atexit
import datetime as dt
import logging
import os
import secrets
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tracenest._version import __version__
from tracenest.core.serialization import bounded_json, to_jsonable
from tracenest.sdk.redaction import Redactor
from tracenest.sdk.sampling import Sampler
from tracenest.sdk.transport import Transport

log = logging.getLogger("tracenest.sdk")
DEFAULT_ENDPOINT = "http://127.0.0.1:7331"


def now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


@dataclass
class Config:
    project: str = "default"
    endpoint: str = DEFAULT_ENDPOINT
    api_key: str | None = None
    environment: str | None = None
    data_dir: Path = field(default_factory=lambda: Path.home() / ".tracenest")
    enabled: bool = True
    sample_rate: float = 1.0
    capture_inputs: bool = True
    capture_outputs: bool = True
    max_payload_bytes: int = 256 * 1024
    queue_size: int = 10_000
    batch_size: int = 100
    flush_interval: float = 1.0
    max_retries: int = 3
    timeout: float = 5.0
    buffer_max_bytes: int = 50 * 1024 * 1024
    offline_buffer: bool = True
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    # model -> {"input_per_1k": float, "output_per_1k": float}; cost is only
    # estimated for models listed here. TraceHarbor ships no built-in prices.
    pricing: dict[str, dict[str, float]] = field(default_factory=dict)


class Client:
    def __init__(self, config: Config, redactor: Redactor) -> None:
        self.config = config
        self.redactor = redactor
        self.sampler = Sampler(config.sample_rate)
        self.transport: Transport | None = None
        if config.enabled:
            self.transport = Transport(
                endpoint=config.endpoint,
                project=config.project,
                environment=config.environment,
                api_key=config.api_key,
                sdk_version=__version__,
                queue_size=config.queue_size,
                batch_size=config.batch_size,
                flush_interval=config.flush_interval,
                max_retries=config.max_retries,
                timeout=config.timeout,
                buffer_dir=(Path(config.data_dir) / "sdk-buffer") if config.offline_buffer else None,
                buffer_max_bytes=config.buffer_max_bytes,
            )

    @property
    def recording(self) -> bool:
        return self.transport is not None

    def sanitize(self, value: Any) -> Any:
        """Serialize -> redact -> bound size. Result is JSON-compatible."""
        import json

        data = self.redactor.redact(to_jsonable(value))
        return json.loads(bounded_json(data, self.config.max_payload_bytes))

    def emit(
        self,
        type_: str,
        trace_id: str,
        span_id: str | None,
        data: dict[str, Any],
        timestamp: str | None = None,
    ) -> None:
        if self.transport is None:
            return
        self.transport.enqueue(
            {
                "event_id": secrets.token_hex(12),
                "type": type_,
                "trace_id": trace_id,
                "span_id": span_id,
                "timestamp": timestamp or now_iso(),
                "data": data,
            }
        )

    def estimate_cost(self, model: str | None, prompt: int | None, completion: int | None) -> float | None:
        if not model or model not in self.config.pricing:
            return None
        price = self.config.pricing[model]
        if prompt is None and completion is None:
            return None
        return round(
            (prompt or 0) / 1000 * price.get("input_per_1k", 0.0)
            + (completion or 0) / 1000 * price.get("output_per_1k", 0.0),
            8,
        )

    def flush(self, timeout: float = 5.0) -> bool:
        return self.transport.flush(timeout) if self.transport else True

    def shutdown(self, timeout: float = 5.0) -> None:
        if self.transport:
            self.transport.shutdown(timeout)

    def diagnostics(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "enabled": self.config.enabled,
            "project": self.config.project,
            "endpoint": self.config.endpoint,
            "sample_rate": self.config.sample_rate,
        }
        if self.transport:
            out.update(self.transport.stats())
        return out


_client: Client | None = None
_lock = threading.Lock()
_atexit_registered = False


def get_client() -> Client | None:
    return _client


def init(
    project: str | None = None,
    *,
    endpoint: str | None = None,
    data_dir: str | os.PathLike[str] | None = None,
    api_key: str | None = None,
    environment: str | None = None,
    enabled: bool | None = None,
    sample_rate: float = 1.0,
    capture_inputs: bool = True,
    capture_outputs: bool = True,
    max_payload_bytes: int = 256 * 1024,
    redaction: bool | dict[str, Any] | Redactor = True,
    queue_size: int = 10_000,
    batch_size: int = 100,
    flush_interval: float = 1.0,
    max_retries: int = 3,
    timeout: float = 5.0,
    offline_buffer: bool = True,
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    pricing: dict[str, dict[str, float]] | None = None,
) -> Client:
    """Initialise the global SDK client. Safe to call more than once.

    ``redaction`` may be ``True``/``False`` or a dict with ``keys``, ``patterns``
    and ``detect_secrets``. Environment variables ``TRACENEST_ENDPOINT``,
    ``TRACENEST_API_KEY``, ``TRACENEST_PROJECT`` and ``TRACENEST_ENABLED``
    provide defaults.
    """
    global _client, _atexit_registered
    env_enabled = os.environ.get("TRACENEST_ENABLED")
    if enabled is None:
        enabled = True if env_enabled is None else env_enabled.strip().lower() in {"1", "true", "yes"}
    cfg = Config(
        project=project or os.environ.get("TRACENEST_PROJECT") or "default",
        endpoint=endpoint or os.environ.get("TRACENEST_ENDPOINT") or DEFAULT_ENDPOINT,
        api_key=api_key or os.environ.get("TRACENEST_API_KEY"),
        environment=environment,
        data_dir=Path(data_dir) if data_dir else Path.home() / ".tracenest",
        enabled=enabled,
        sample_rate=sample_rate,
        capture_inputs=capture_inputs,
        capture_outputs=capture_outputs,
        max_payload_bytes=max_payload_bytes,
        queue_size=queue_size,
        batch_size=batch_size,
        flush_interval=flush_interval,
        max_retries=max_retries,
        timeout=timeout,
        offline_buffer=offline_buffer,
        tags=list(tags or []),
        metadata=dict(metadata or {}),
        pricing=dict(pricing or {}),
    )
    if isinstance(redaction, Redactor):
        redactor = redaction
    elif isinstance(redaction, dict):
        redactor = Redactor(**{"enabled": True, **redaction})
    else:
        redactor = Redactor(enabled=bool(redaction))
    with _lock:
        old = _client
        _client = Client(cfg, redactor)
        if not _atexit_registered:
            atexit.register(shutdown)
            _atexit_registered = True
    if old is not None:
        old.shutdown(timeout=2.0)
    return _client


def flush(timeout: float = 5.0) -> bool:
    """Block until queued telemetry was delivered or buffered. Returns True on success."""
    c = _client
    return c.flush(timeout) if c else True


def shutdown(timeout: float = 5.0) -> None:
    global _client
    with _lock:
        c, _client = _client, None
    if c is not None:
        try:
            c.shutdown(timeout)
        except Exception:  # pragma: no cover  # noqa: S110
            pass


def diagnostics() -> dict[str, Any]:
    c = _client
    return c.diagnostics() if c else {"enabled": False, "initialized": False}
