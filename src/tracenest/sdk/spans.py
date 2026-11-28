"""Spans: the unit of instrumentation.

Guarantees: instrumentation errors never reach user code, exceptions raised by
user code are recorded and re-raised unchanged, return values are untouched.
"""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from types import TracebackType
from typing import Any, Literal

from tracenest.sdk import context as ctx
from tracenest.sdk.client import Client, get_client, new_span_id, new_trace_id, now_iso
from tracenest.sdk.context import SpanContext

log = logging.getLogger("tracenest.sdk")

_MISSING: Any = object()


class Span:
    def __init__(
        self,
        name: str,
        span_type: str = "custom",
        *,
        client: Client | None,
        trace_id: str,
        parent_span_id: str | None,
        sampled: bool,
        attributes: dict[str, Any] | None = None,
        is_root: bool = False,
    ) -> None:
        self.name = name
        self.span_type = span_type
        self.trace_id = trace_id
        self.span_id = new_span_id()
        self.parent_span_id = parent_span_id
        self.sampled = sampled
        self.is_root = is_root
        self._client = client
        self._recording = bool(client and client.recording and sampled)
        self._attributes: dict[str, Any] = {}
        self._input: Any = _MISSING
        self._output: Any = _MISSING
        self._status = "ok"
        self._error: dict[str, Any] | None = None
        self._links: list[dict[str, Any]] = []
        self._pending_events: list[tuple[str, dict[str, Any], str]] = []
        self._started = False
        self._ended = False
        self._t0 = 0.0
        self._token: Any = None
        if attributes:
            self.set_attributes(attributes)

    # ----------------------------------------------------------------- info
    @property
    def context(self) -> SpanContext:
        return SpanContext(self.trace_id, self.span_id, self.sampled)

    @property
    def is_recording(self) -> bool:
        return self._recording

    # ------------------------------------------------------------ recording
    def set_attribute(self, key: str, value: Any) -> Span:
        if self._recording:
            try:
                self._attributes[str(key)] = self._client.sanitize(value)  # type: ignore[union-attr]
            except Exception:  # noqa: S110
                pass
        return self

    def set_attributes(self, attrs: dict[str, Any]) -> Span:
        for k, v in attrs.items():
            self.set_attribute(k, v)
        return self

    def set_input(self, value: Any) -> Span:
        if self._recording and self._client.config.capture_inputs:  # type: ignore[union-attr]
            self._input = self._safe_payload(value)
        return self

    def set_output(self, value: Any) -> Span:
        if self._recording and self._client.config.capture_outputs:  # type: ignore[union-attr]
            self._output = self._safe_payload(value)
        return self

    def _safe_payload(self, value: Any) -> Any:
        try:
            return self._client.sanitize(value)  # type: ignore[union-attr]
        except Exception:
            return "<unserializable>"

    def add_event(self, name: str, payload: dict[str, Any] | None = None) -> Span:
        if not self._recording:
            return self
        try:
            data = {"name": name, "payload": self._client.sanitize(payload or {})}  # type: ignore[union-attr]
            if self._started and not self._ended:
                self._client.emit("span.event", self.trace_id, self.span_id, data)  # type: ignore[union-attr]
            else:
                self._pending_events.append(("span.event", data, now_iso()))
        except Exception:  # noqa: S110
            pass
        return self

    def add_link(self, trace_id: str, span_id: str, attributes: dict[str, Any] | None = None) -> Span:
        if self._recording:
            self._links.append(
                {"trace_id": trace_id, "span_id": span_id, "attributes": self._safe_payload(attributes or {})}
            )
        return self

    def set_status(self, status: str, message: str | None = None) -> Span:
        if status not in ("ok", "error", "cancelled"):
            return self
        self._status = status
        if status == "error" and message and self._error is None:
            self._error = {"type": "Error", "message": message, "stacktrace": None}
        return self

    def record_exception(self, exc: BaseException) -> Span:
        self._status = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
        if self._recording:
            try:
                tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                red = self._client.redactor  # type: ignore[union-attr]
                self._error = {
                    "type": type(exc).__name__,
                    "message": red.redact_str(str(exc))[:5000],
                    "stacktrace": red.redact_str(tb)[:20_000],
                }
            except Exception:  # noqa: S110
                self._error = {"type": type(exc).__name__, "message": "", "stacktrace": None}
        return self

    # LLM / tool conveniences -------------------------------------------------
    def set_model(self, model: str, provider: str | None = None, **params: Any) -> Span:
        self.set_attribute("llm.model", model)
        if provider:
            self.set_attribute("llm.provider", provider)
        for k, v in params.items():
            self.set_attribute(f"llm.request.{k}", v)
        return self

    def set_usage(
        self,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        total_tokens: int | None = None,
    ) -> Span:
        if not self._recording:
            return self
        if total_tokens is None and (prompt_tokens is not None or completion_tokens is not None):
            total_tokens = (prompt_tokens or 0) + (completion_tokens or 0)
        for key, val in (
            ("llm.usage.prompt_tokens", prompt_tokens),
            ("llm.usage.completion_tokens", completion_tokens),
            ("llm.usage.total_tokens", total_tokens),
        ):
            if val is not None:
                self._attributes[key] = int(val)
        cost = self._client.estimate_cost(  # type: ignore[union-attr]
            self._attributes.get("llm.model"), prompt_tokens, completion_tokens
        )
        if cost is not None:
            self._attributes["cost.estimated_usd"] = cost
        return self

    def set_tool(self, name: str, **metadata: Any) -> Span:
        self.set_attribute("tool.name", name)
        for k, v in metadata.items():
            self.set_attribute(f"tool.{k}", v)
        return self

    # ------------------------------------------------------------ lifecycle
    def start(self) -> Span:
        if self._started:
            return self
        self._started = True
        self._t0 = time.perf_counter()
        try:
            self._token = ctx.attach(self)
            if not self._recording:
                return self
            client = self._client
            assert client is not None
            started = now_iso()
            if self.is_root:
                client.emit(
                    "trace.start",
                    self.trace_id,
                    None,
                    {
                        "name": self.name,
                        "metadata": client.sanitize(client.config.metadata),
                        "tags": list(client.config.tags),
                    },
                    started,
                )
            data: dict[str, Any] = {
                "name": self.name,
                "span_type": self.span_type,
                "parent_span_id": self.parent_span_id,
                "attributes": dict(self._attributes),
            }
            if self._input is not _MISSING:
                data["input"] = self._input
            client.emit("span.start", self.trace_id, self.span_id, data, started)
            for type_, ev, ts in self._pending_events:
                client.emit(type_, self.trace_id, self.span_id, ev, ts)
            self._pending_events.clear()
        except Exception:
            log.debug("tracenest: span start failed", exc_info=True)
        return self

    def end(self) -> None:
        if self._ended:
            return
        self._ended = True
        try:
            if self._token is not None:
                ctx.detach(self._token)
            if not self._recording:
                return
            client = self._client
            assert client is not None
            duration_ms = (time.perf_counter() - self._t0) * 1000
            ended = now_iso()
            data: dict[str, Any] = {
                "status": self._status,
                "duration_ms": round(duration_ms, 3),
                "attributes": dict(self._attributes),
            }
            if self._input is not _MISSING:
                data["input"] = self._input
            if self._output is not _MISSING:
                data["output"] = self._output
            if self._error is not None:
                data["error"] = self._error
            if self._links:
                data["links"] = self._links
            client.emit("span.end", self.trace_id, self.span_id, data, ended)
            if self.is_root:
                client.emit(
                    "trace.end",
                    self.trace_id,
                    None,
                    {"status": self._status, "duration_ms": round(duration_ms, 3)},
                    ended,
                )
        except Exception:
            log.debug("tracenest: span end failed", exc_info=True)

    # ------------------------------------------------------ context managers
    def __enter__(self) -> Span:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        if exc is not None:
            self.record_exception(exc)
        self.end()
        return False  # never swallow the user's exception

    async def __aenter__(self) -> Span:
        return self.start()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> Literal[False]:
        return self.__exit__(exc_type, exc, tb)


def start_span(
    name: str,
    span_type: str = "custom",
    *,
    attributes: dict[str, Any] | None = None,
    parent: Span | SpanContext | None | Any = _MISSING,
) -> Span:
    """Create a span (use as a context manager or call ``.start()``/``.end()``).

    The parent defaults to the span active in the current execution context.
    """
    try:
        client = get_client()
        parent_ctx: Span | SpanContext | None = ctx.get_current_span() if parent is _MISSING else parent
        if parent_ctx is not None:
            return Span(
                name,
                span_type,
                client=client,
                trace_id=parent_ctx.trace_id,
                parent_span_id=parent_ctx.span_id,
                sampled=parent_ctx.sampled,
                attributes=attributes,
            )
        sampled = bool(client and client.recording and client.sampler.should_sample())
        return Span(
            name,
            span_type,
            client=client,
            trace_id=new_trace_id(),
            parent_span_id=None,
            sampled=sampled,
            attributes=attributes,
            is_root=True,
        )
    except Exception:  # instrumentation must never break the caller
        return Span(name, span_type, client=None, trace_id="0" * 32, parent_span_id=None, sampled=False)


def trace(name: str, *, attributes: dict[str, Any] | None = None) -> Span:
    """Context manager for a workflow. Creates a new trace when none is active,
    otherwise a nested span of type ``workflow``."""
    return start_span(name, "trace" if ctx.get_current_span() is None else "workflow", attributes=attributes)
