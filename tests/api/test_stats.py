import pytest

from tests.conftest import ev


def make_trace(c, i, *, status="ok", dur=100.0, tool="lookup", model="m1", env="dev", project="p1", error=False,
               ts="2026-01-01T10:00:00Z"):
    tid, root, child = f"trace{i:04d}", f"root{i:05d}", f"tool{i:05d}"
    evs = [
        ev(f"s{i}e000001", "trace.start", tid, None, ts, name=f"wf{i}"),
        ev(f"s{i}e000002", "span.start", tid, root, ts, name="planner", span_type="agent"),
        ev(f"s{i}e000003", "span.start", tid, child, ts, name=tool, span_type="tool", parent_span_id=root,
           attributes={"tool.name": tool}, input={"city": "Paris", "n": 3}),
        ev(f"s{i}e000004", "span.end", tid, child, ts, status="error" if error else "ok", duration_ms=dur / 2,
           output={"temp": 20}, **({"error": {"type": "TimeoutError", "message": "slow"}} if error else {}),
           attributes={"llm.model": model, "llm.usage.prompt_tokens": 10, "llm.usage.completion_tokens": 5, "llm.usage.total_tokens": 15,
                       "cost.estimated_usd": 0.01} if model else {}),
        ev(f"s{i}e000005", "span.end", tid, root, ts, status=status, duration_ms=dur),
        ev(f"s{i}e000006", "trace.end", tid, None, ts, status=status, duration_ms=dur),
    ]
    r = c.post("/api/v1/ingest/events", json={"project": project, "environment": env, "events": evs})
    assert r.json()["accepted"] == 6, r.json()


@pytest.fixture()
def populated(client):
    for i, d in enumerate([100, 200, 300, 400, 1000]):
        make_trace(client, i, dur=d, status="error" if i == 4 else "ok", error=i == 4)
    make_trace(client, 9, project="p2", env="prod", tool="send_email", model=None, dur=50, ts="2026-01-02T10:00:00Z")
    return client


def test_overview_numbers_come_from_data(populated):
    o = populated.get("/api/v1/stats/overview", params={"project": "p1"}).json()
    assert o["total"] == 5 and o["ok"] == 4 and o["error"] == 1 and o["success_rate"] == 0.8
    assert o["avg_latency_ms"] == pytest.approx(400)
    assert o["p50_latency_ms"] == pytest.approx(300) and o["p95_latency_ms"] == pytest.approx(880)
    assert o["total_tokens"] == 75 and o["cost_usd"] == pytest.approx(0.05)
    assert {d["error_type"]: d["count"] for d in o["failure_distribution"]} == {"TimeoutError": 1, "unknown": 1}
    assert {x["name"] for x in o["failing_spans"]} == {"lookup", "planner"} and o["slowest_spans"][0]["name"] == "planner"
    assert len(o["recent"]) == 5


def test_overview_empty_has_nulls_not_zeros(client):
    o = client.get("/api/v1/stats/overview").json()
    assert o["total"] == 0 and o["success_rate"] is None and o["p95_latency_ms"] is None
    assert o["total_tokens"] is None and o["cost_usd"] is None


def test_overview_filters(populated):
    assert populated.get("/api/v1/stats/overview", params={"environment": "prod"}).json()["total"] == 1
    assert populated.get("/api/v1/stats/overview", params={"status": "error"}).json()["total"] == 1
    assert populated.get("/api/v1/stats/overview", params={"started_after": "2026-01-02T00:00:00Z"}).json()["total"] == 1
    assert populated.get("/api/v1/stats/overview", params={"project": "p2"}).json()["total_tokens"] is None  # no tokens reported


def test_timeseries_buckets(populated):
    d = populated.get("/api/v1/stats/timeseries", params={"bucket": "day"}).json()["items"]
    assert [x["bucket"] for x in d] == ["2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"]
    assert d[0]["total"] == 5 and d[0]["errors"] == 1 and d[0]["p95_ms"] == pytest.approx(880)
    h = populated.get("/api/v1/stats/timeseries", params={"bucket": "hour"}).json()["items"]
    assert h[0]["bucket"] == "2026-01-01T10:00:00Z"


def test_tools_and_detail(populated):
    t = {x["name"]: x for x in populated.get("/api/v1/stats/tools").json()["items"]}
    assert t["lookup"]["invocations"] == 5 and t["lookup"]["errors"] == 1 and t["lookup"]["success_rate"] == 0.8
    assert t["send_email"]["invocations"] == 1
    d = populated.get("/api/v1/stats/tools/detail", params={"name": "lookup"}).json()
    assert d["observed_input_schema"] == {"city": ["str"], "n": ["int"]}
    assert d["last_output"] == {"temp": 20} and d["error_history"][0]["error_type"] == "TimeoutError"
    assert len(d["trace_ids"]) == 5
    assert populated.get("/api/v1/stats/tools/detail", params={"name": "nope"}).status_code == 404


def test_models_agents_facets(populated):
    m = populated.get("/api/v1/stats/models").json()["items"]
    assert m == [{"model": "m1", "calls": 5, "prompt_tokens": 50, "completion_tokens": 25, "total_tokens": 75,
                  "cost_usd": pytest.approx(0.05), "avg_ms": pytest.approx(m[0]["avg_ms"])}]
    a = populated.get("/api/v1/stats/agents").json()["items"]
    assert a[0]["name"] == "planner" and a[0]["runs"] == 6 and a[0]["errors"] == 1
    f = populated.get("/api/v1/stats/facets").json()
    assert f["models"] == ["m1"] and set(f["tools"]) == {"lookup", "send_email"} and f["agents"] == ["planner"]
    assert set(f["projects"]) >= {"p1", "p2"} and set(f["environments"]) == {"dev", "prod"}


def test_trace_list_environment_and_new_filters(populated):
    items = populated.get("/api/v1/traces", params={"environment": "prod"}).json()["items"]
    assert len(items) == 1 and items[0]["environment"] == "prod"
    assert populated.get("/api/v1/traces", params={"tool": "send_email"}).json()["total"] == 1
    assert populated.get("/api/v1/traces", params={"agent": "planner"}).json()["total"] == 6
    assert populated.get("/api/v1/traces", params={"min_duration_ms": 350, "max_duration_ms": 500}).json()["total"] == 1
    assert populated.get("/api/v1/traces/trace0000").json()["environment"] == "dev"


def test_stats_respect_project_isolation(tmp_path):
    from fastapi.testclient import TestClient

    from tests.security.test_auth import auth, make_key
    from tracenest.api.app import create_app
    from tracenest.config import load_settings

    s = load_settings(tmp_path / "d", host="0.0.0.0", allow_remote=True)  # noqa: S104
    with TestClient(create_app(s)) as c:
        ka, kb = make_key(s, "proj-a"), make_key(s, "proj-b")
        c.post("/api/v1/ingest/events", headers=auth(ka), json={"project": "proj-a", "events": [
            ev("iso00001a", "trace.start", "isotrace1", None, name="x"),
            ev("iso00002a", "trace.end", "isotrace1", None, status="ok", duration_ms=5)]})
        assert c.get("/api/v1/stats/overview", headers=auth(ka)).json()["total"] == 1
        assert c.get("/api/v1/stats/overview", headers=auth(kb)).json()["total"] == 0
        assert c.get("/api/v1/stats/overview").status_code == 401
        assert c.get("/api/v1/stats/facets", headers=auth(kb)).json()["projects"] == ["proj-b"]
