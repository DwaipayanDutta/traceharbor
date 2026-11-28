"""``@observe`` decorator for sync/async functions and (async) generators."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, TypeVar, overload

from tracenest.sdk.spans import Span, start_span

F = TypeVar("F", bound=Callable[..., Any])


def _capture_args(sig: inspect.Signature | None, args: tuple[Any, ...], kwargs: dict[str, Any], ignore: set[str]) -> dict[str, Any]:
    try:
        if sig is None:
            return {"args": list(args), "kwargs": kwargs}
        bound = sig.bind_partial(*args, **kwargs)
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(bound.arguments.items()):
            if k in ignore or (i == 0 and k in ("self", "cls")):
                continue
            out[k] = v
        return out
    except Exception:
        return {"args": list(args), "kwargs": kwargs}


@overload
def observe(func: F) -> F: ...
@overload
def observe(
    func: None = None,
    *,
    name: str | None = None,
    span_type: str = "function",
    capture_input: bool | None = None,
    capture_output: bool | None = None,
    attributes: dict[str, Any] | None = None,
    ignore_args: tuple[str, ...] = (),
) -> Callable[[F], F]: ...


def observe(
    func: Any = None,
    *,
    name: str | None = None,
    span_type: str = "function",
    capture_input: bool | None = None,
    capture_output: bool | None = None,
    attributes: dict[str, Any] | None = None,
    ignore_args: tuple[str, ...] = (),
) -> Any:
    """Trace a function. Usable as ``@observe`` or ``@observe(name=...)``.

    The wrapped function's return value and exceptions are passed through
    unchanged. If the SDK is not initialised the function runs untraced.
    """

    def decorate(fn: Any) -> Any:
        span_name: str = name or str(getattr(fn, "__qualname__", getattr(fn, "__name__", "function")))
        try:
            sig: inspect.Signature | None = inspect.signature(fn)
        except (TypeError, ValueError):
            sig = None
        ignore = set(ignore_args)

        def begin(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Span:
            span = start_span(span_name, span_type or "function", attributes=attributes)
            if span.is_recording and capture_input is not False:
                span.set_input(_capture_args(sig, args, kwargs, ignore))
            return span.start()

        def finish_ok(span: Span, result: Any) -> None:
            if span.is_recording and capture_output is not False:
                span.set_output(result)

        if inspect.isasyncgenfunction(fn):

            @functools.wraps(fn)
            async def agen_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = begin(args, kwargs)
                try:
                    async for item in fn(*args, **kwargs):
                        yield item
                except GeneratorExit:
                    raise
                except BaseException as exc:
                    span.record_exception(exc)
                    raise
                finally:
                    span.end()

            return agen_wrapper

        if inspect.isgeneratorfunction(fn):

            @functools.wraps(fn)
            def gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = begin(args, kwargs)
                try:
                    return (yield from fn(*args, **kwargs))
                except GeneratorExit:
                    raise
                except BaseException as exc:
                    span.record_exception(exc)
                    raise
                finally:
                    span.end()

            return gen_wrapper

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = begin(args, kwargs)
                try:
                    result = await fn(*args, **kwargs)
                except BaseException as exc:
                    span.record_exception(exc)
                    span.end()
                    raise
                finish_ok(span, result)
                span.end()
                return result

            return async_wrapper

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            span = begin(args, kwargs)
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:
                span.record_exception(exc)
                span.end()
                raise
            finish_ok(span, result)
            span.end()
            return result

        return sync_wrapper

    if func is not None and callable(func):
        return decorate(func)
    return decorate
