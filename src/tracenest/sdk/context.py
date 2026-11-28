"""Execution-context propagation based on :mod:`contextvars`.

``asyncio`` tasks inherit the context automatically. Plain threads and
``ThreadPoolExecutor`` do *not*; use ``contextvars.copy_context().run`` or pass
``parent=span.context`` to :func:`tracenest.start_span`.
"""

from __future__ import annotations

from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tracenest.sdk.spans import Span


@dataclass(frozen=True)
class SpanContext:
    trace_id: str
    span_id: str
    sampled: bool = True


_current_span: ContextVar[Span | None] = ContextVar("tracenest_current_span", default=None)


def get_current_span() -> Span | None:
    return _current_span.get()


def attach(span: Span) -> Token[Span | None]:
    return _current_span.set(span)


def detach(token: Token[Span | None]) -> None:
    try:
        _current_span.reset(token)
    except (ValueError, RuntimeError):
        # Token created in a different Context (e.g. generator resumed elsewhere).
        _current_span.set(None)
