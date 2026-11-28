import asyncio
import threading
import time

import pytest

import tracenest
from tracenest import init, observe, start_span, trace
from tracenest.sdk import client as client_mod
from tracenest.sdk.transport import Transport


class FakeTransport:
    def __init__(self):
        self.events = []

    def enqueue(self, e):
        self.events.append(e)
        return True

    def flush(self, timeout=5.0):
        return True

    def shutdown(self, timeout=5.0):
        pass

    def stats(self):
        return {}

    def types(self):
        return [e["type"] for e in self.events]

    def of(self, t):
        return [e for e in self.events if e["type"] == t]


@pytest.fixture()
def sdk(tmp_path):
    c = init(project="t", endpoint="http://127.0.0.1:9", data_dir=tmp_path, offline_buffer=False,
             flush_interval=0.05, max_retries=0)
    c.transport.shutdown(0.5)
    fake = FakeTransport()
    c.transport = fake
    yield fake
    client_mod._client = None


def test_sync_decorator_events_and_return_value(sdk):
    @observe(name="agent", span_type="agent")
    def f(a, b=2):
        return a + b

    assert f(1, b=5) == 6
    assert sdk.types() == ["trace.start", "span.start", "span.end", "trace.end"]
    end = sdk.of("span.end")[0]["data"]
    assert end["output"] == 6 and end["status"] == "ok" and end["duration_ms"] >= 0
    assert sdk.of("span.start")[0]["data"]["input"] == {"a": 1, "b": 5}
    assert f.__name__ == "f"


def test_bare_decorator_and_async(sdk):
    @observe
    async def g(x):
        await asyncio.sleep(0)
        return x * 2

    assert asyncio.run(g(4)) == 8
    assert sdk.of("span.start")[0]["data"]["name"].endswith("g")


def test_nested_spans_share_trace_and_link_parents(sdk):
    @observe(name="inner")
    def inner():
        return 1

    @observe(name="outer")
    def outer():
        with start_span("manual", "tool"):
            return inner()

    outer()
    starts = {e["data"]["name"]: e for e in sdk.of("span.start")}
    assert len({e["trace_id"] for e in sdk.events}) == 1
    assert len(sdk.of("trace.start")) == 1  # only the root creates a trace
    assert starts["outer"]["data"]["parent_span_id"] is None
    assert starts["manual"]["data"]["parent_span_id"] == starts["outer"]["span_id"]
    assert starts["inner"]["data"]["parent_span_id"] == starts["manual"]["span_id"]


def test_concurrent_async_traces_are_isolated(sdk):
    @observe(name="child")
    async def child(i):
        await asyncio.sleep(0.01)
        return i

    @observe(name="root")
    async def root(i):
        await asyncio.sleep(0.005 * (i % 3))
        return await child(i)

    async def main():
        return await asyncio.gather(*(root(i) for i in range(20)))

    assert asyncio.run(main()) == list(range(20))
    starts = sdk.of("span.start")
    by_id = {e["span_id"]: e for e in starts}
    roots = [e for e in starts if e["data"]["name"] == "root"]
    assert len({e["trace_id"] for e in roots}) == 20
    for e in starts:
        if e["data"]["name"] == "child":
            parent = by_id[e["data"]["parent_span_id"]]
            assert parent["trace_id"] == e["trace_id"]  # child never attached to another trace


def test_exception_is_recorded_and_reraised_unchanged(sdk):
    boom = ValueError("bad thing")

    @observe(name="x")
    def f():
        raise boom

    with pytest.raises(ValueError) as ei:
        f()
    assert ei.value is boom
    end = sdk.of("span.end")[0]["data"]
    assert end["status"] == "error" and end["error"]["type"] == "ValueError"
    assert "Traceback" in end["error"]["stacktrace"]
    assert sdk.of("trace.end")[0]["data"]["status"] == "error"


def test_trace_context_manager_propagates_exception(sdk):
    with pytest.raises(RuntimeError):
        with trace("wf"):
            raise RuntimeError("x")
    assert sdk.of("trace.end")[0]["data"]["status"] == "error"


def test_redaction_and_capture_policies(sdk):
    @observe(capture_input=False)
    def f(secret_arg):
        return {"password": "hunter2", "ok": 1}

    f("v")
    assert "input" not in sdk.of("span.start")[0]["data"]
    assert sdk.of("span.end")[0]["data"]["output"] == {"password": "[REDACTED]", "ok": 1}


def test_content_capture_disabled_globally(tmp_path):
    c = init(project="t", endpoint="http://127.0.0.1:9", data_dir=tmp_path, offline_buffer=False,
             capture_inputs=False, capture_outputs=False)
    c.transport.shutdown(0.5)
    c.transport = fake = FakeTransport()

    @observe
    def f(x):
        return x

    f(1)
    assert "input" not in fake.of("span.start")[0]["data"] and "output" not in fake.of("span.end")[0]["data"]
    client_mod._client = None


def test_sampling_zero_records_nothing_but_runs(tmp_path):
    c = init(project="t", endpoint="http://127.0.0.1:9", data_dir=tmp_path, offline_buffer=False, sample_rate=0.0)
    c.transport.shutdown(0.5)
    c.transport = fake = FakeTransport()

    @observe
    def f():
        return "ran"

    assert f() == "ran" and fake.events == []
    client_mod._client = None


def test_uninitialised_sdk_is_a_noop():
    client_mod._client = None

    @observe
    def f():
        return 3

    assert f() == 3
    with trace("x") as span:
        span.set_attribute("a", 1)
    assert tracenest.diagnostics()["enabled"] is False


def test_instrumentation_failure_never_breaks_user_code(sdk, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("sdk bug")

    monkeypatch.setattr(client_mod.Client, "emit", broken)

    @observe
    def f():
        return "fine"

    assert f() == "fine"
    with pytest.raises(KeyError):
        with start_span("s"):
            raise KeyError("user error preserved")


def test_generator_decorator(sdk):
    @observe(name="gen")
    def gen():
        yield 1
        yield 2

    assert list(gen()) == [1, 2]
    assert sdk.of("span.end")[0]["data"]["status"] == "ok"


def test_model_usage_and_cost_only_when_priced(tmp_path):
    c = init(project="t", endpoint="http://127.0.0.1:9", data_dir=tmp_path, offline_buffer=False,
             pricing={"priced": {"input_per_1k": 1.0, "output_per_1k": 2.0}})
    c.transport.shutdown(0.5)
    c.transport = fake = FakeTransport()
    with start_span("a", "llm") as s:
        s.set_model("priced").set_usage(prompt_tokens=1000, completion_tokens=500)
    with start_span("b", "llm") as s:
        s.set_model("unpriced").set_usage(prompt_tokens=1000, completion_tokens=500)
    a, b = (e["data"]["attributes"] for e in fake.of("span.end"))
    assert a["cost.estimated_usd"] == 2.0 and a["llm.usage.total_tokens"] == 1500
    assert "cost.estimated_usd" not in b
    client_mod._client = None


def test_threads_do_not_inherit_context_unless_propagated(sdk):
    import contextvars

    seen = {}

    def worker(copy):
        with start_span("w") as s:
            seen[copy] = s.parent_span_id

    with start_span("root") as root:
        t1 = threading.Thread(target=worker, args=("plain",))
        ctx = contextvars.copy_context()
        t2 = threading.Thread(target=lambda: ctx.run(worker, "copied"))
        for t in (t1, t2):
            t.start()
            t.join()
    assert seen["plain"] is None and seen["copied"] == root.span_id


# ------------------------------------------------------------ transport
def _transport(tmp_path, endpoint="http://127.0.0.1:9", **kw):
    kw.setdefault("flush_interval", 0.05)
    kw.setdefault("max_retries", 0)
    return Transport(endpoint=endpoint, project="p", environment=None, buffer_dir=tmp_path / "buf", **kw)


def _event(i):
    return {"event_id": f"evt{i:08d}", "type": "span.event", "trace_id": "trace0001", "span_id": "span0001",
            "timestamp": "2026-01-01T00:00:00Z", "data": {"name": "n"}}


def test_queue_saturation_drops_without_blocking(tmp_path):
    t = _transport(tmp_path, queue_size=5, batch_size=1)
    gate = threading.Event()
    t._post = lambda data: (gate.wait(5), ("ok", None))[1]  # type: ignore[method-assign]
    start = time.perf_counter()
    results = [t.enqueue(_event(i)) for i in range(200)]
    assert time.perf_counter() - start < 1.0  # never blocks the caller
    assert results.count(False) > 0 and t.stats()["dropped_queue_full"] == results.count(False)
    gate.set()
    t.shutdown(2)


def test_retry_then_success(tmp_path):
    t = _transport(tmp_path, max_retries=2)
    calls = []

    def post(data):
        calls.append(1)
        return ("retry", "HTTP 503") if len(calls) < 3 else ("ok", None)

    t._post = post  # type: ignore[method-assign]
    t.enqueue(_event(1))
    assert t.flush(5) and len(calls) == 3 and t.stats()["sent"] == 1
    t.shutdown(1)


def test_permanent_rejection_is_dropped_not_retried(tmp_path):
    t = _transport(tmp_path, max_retries=3)
    calls = []
    t._post = lambda data: (calls.append(1), ("drop", "HTTP 422"))[1]  # type: ignore[method-assign]
    t.enqueue(_event(1))
    t.flush(3)
    assert len(calls) == 1 and t.stats()["dropped_rejected"] == 1
    t.shutdown(1)


def test_server_unavailable_buffers_then_recovers(tmp_path, settings):
    from tests.conftest import LiveServer, free_port

    port = free_port()
    t = _transport(tmp_path, endpoint=f"http://127.0.0.1:{port}", timeout=0.5)
    ev1 = {**_event(1), "type": "trace.start", "data": {"name": "offline-trace"}}
    t.enqueue(ev1)
    assert t.flush(5)
    assert t.stats()["buffered_batches_on_disk"] == 1  # nothing lost, agent unaffected

    srv = LiveServer(settings, port=port).start()
    try:
        t._next_attempt = 0.0  # skip circuit-breaker wait
        t.enqueue({**_event(2), "type": "trace.start", "trace_id": "trace0002", "data": {"name": "online-trace"}})
        assert t.flush(5)
        deadline = time.time() + 5
        while time.time() < deadline and t.stats()["buffered_batches_on_disk"]:
            time.sleep(0.05)
        assert t.stats()["buffered_batches_on_disk"] == 0
        import json
        import urllib.request
        data = json.load(urllib.request.urlopen(f"{srv.url}/api/v1/traces"))  # noqa: S310
        assert {i["name"] for i in data["items"]} == {"offline-trace", "online-trace"}
    finally:
        srv.stop()
        t.shutdown(1)


def test_shutdown_persists_unsent_events(tmp_path):
    t = _transport(tmp_path, timeout=0.2)
    for i in range(10):
        t.enqueue(_event(i))
    t.shutdown(3)
    assert t.stats()["buffered_batches_on_disk"] >= 1 and t.stats()["queue_depth"] == 0


def test_buffer_full_is_counted(tmp_path):
    t = _transport(tmp_path, buffer_max_bytes=10, timeout=0.2)
    t.enqueue(_event(1))
    t.flush(3)
    assert t.stats()["dropped_buffer_full"] == 1
    t.shutdown(1)
