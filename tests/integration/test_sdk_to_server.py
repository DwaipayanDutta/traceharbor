import json
import time
import urllib.request

import tracenest
from tracenest import init, observe, trace
from tracenest.sdk import client as client_mod


def get(url):
    return json.load(urllib.request.urlopen(url))  # noqa: S310


def test_sdk_traces_reach_server_and_persist(live_server, tmp_path):
    init(project="acceptance-test", endpoint=live_server.url, data_dir=tmp_path / "sdk", flush_interval=0.05)

    @observe(name="sample-agent")
    def sample_agent():
        return "Hello from TraceHarbor"

    @observe(name="tool", span_type="tool")
    def failing():
        raise RuntimeError("tool exploded")

    assert sample_agent() == "Hello from TraceHarbor"
    try:
        with trace("wf"):
            failing()
    except RuntimeError:
        pass
    assert tracenest.flush(10)
    data = get(f"{live_server.url}/api/v1/traces?project=acceptance-test")
    names = {t["name"] for t in data["items"]}
    assert names == {"sample-agent", "wf"}
    wf = next(t for t in data["items"] if t["name"] == "wf")
    assert wf["status"] == "error" and wf["error_count"] == 2
    spans = get(f"{live_server.url}/api/v1/traces/{wf['id']}/spans")["items"]
    tool = next(s for s in spans if s["name"] == "tool")
    detail = get(f"{live_server.url}/api/v1/traces/{wf['id']}/spans/{tool['id']}")
    assert detail["error"]["type"] == "RuntimeError" and "Traceback" in detail["error"]["stacktrace"]
    g = get(f"{live_server.url}/api/v1/traces/{wf['id']}/graph")
    assert {(e["source"], e["target"]) for e in g["edges"]} == {(tool["parent_span_id"], tool["id"])}
    client_mod._client = None


def test_agent_unaffected_when_server_down(tmp_path):
    init(project="x", endpoint="http://127.0.0.1:9", data_dir=tmp_path, max_retries=0, timeout=0.2, flush_interval=0.05)
    t0 = time.perf_counter()

    @observe
    def f(i):
        return i

    assert [f(i) for i in range(200)] == list(range(200))
    assert time.perf_counter() - t0 < 2.0
    tracenest.shutdown(3)
    client_mod._client = None
