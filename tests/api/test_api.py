import json

from tests.conftest import ev, simple_trace


def post(client, events, project="p1", **kw):
    return client.post("/api/v1/ingest/events", json={"project": project, "events": events, **kw})


def test_health_and_version(client):
    h = client.get("/api/v1/health").json()
    assert h["service"] == "tracenest" and h["schema_revision"] == "0002"
    assert client.get("/health").status_code == 200
    assert client.get("/api/v1/version").json()["api"] == "v1"
    assert client.get("/api/v1/health").headers["x-request-id"]


def test_valid_ingestion_and_queries(client):
    r = post(client, simple_trace(), environment="dev")
    assert r.status_code == 200 and r.json()["accepted"] == 4
    t = client.get("/api/v1/traces/trace0001").json()
    assert t["status"] == "ok" and t["span_count"] == 1 and t["total_tokens"] == 10 and t["project"] == "p1"
    spans = client.get("/api/v1/traces/trace0001/spans").json()["items"]
    assert spans[0]["name"] == "root" and spans[0]["has_input"]
    d = client.get("/api/v1/traces/trace0001/spans/aspan0001").json()
    assert d["output"] == {"a": 1} and d["input"]["api_key"] == "[REDACTED]"  # server-side redaction too
    assert client.get("/api/v1/traces/trace0001/graph").json()["roots"] == ["aspan0001"]
    assert client.get("/api/v1/traces/trace0001/timeline").json()["items"][0]["offset_ms"] == 0


def test_invalid_ingestion_rejected_with_consistent_error(client):
    r = client.post("/api/v1/ingest/events", json={"project": "p1", "events": [{"type": "nope"}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert r.json()["error"]["request_id"]
    bad = post(client, [ev("badev0001", "span.start", span_id="s1234567", name="")])
    assert bad.status_code == 200 and bad.json()["rejected"] and bad.json()["accepted"] == 0
    assert post(client, [ev("badev0002", "span.event", name="x")]).json()["rejected"][0]["reason"].startswith("span.event requires")


def test_duplicate_events_idempotent(client):
    evs = simple_trace()
    post(client, evs)
    r = post(client, evs).json()
    assert r["duplicates"] == 4 and r["accepted"] == 0
    assert client.get("/api/v1/traces/trace0001").json()["span_count"] == 1


def test_out_of_order_end_before_start(client):
    evs = simple_trace()
    post(client, [evs[2]])
    post(client, [evs[0], evs[1], evs[3]])
    s = client.get("/api/v1/traces/trace0001/spans").json()["items"][0]
    assert s["name"] == "root" and s["status"] == "ok" and s["duration_ms"] == 1000


def test_pagination_filters_sorting(client):
    for i in range(7):
        evs = simple_trace(f"trace{i:04d}", prefix=chr(ord("a") + i))
        if i % 2:
            evs[2]["data"]["status"] = "error"
            evs[3]["data"]["status"] = "error"
        post(client, evs)
    page = client.get("/api/v1/traces", params={"limit": 3, "offset": 0}).json()
    assert page["total"] == 7 and len(page["items"]) == 3 and page["next_offset"] == 3
    assert client.get("/api/v1/traces", params={"limit": 3, "offset": 6}).json()["next_offset"] is None
    assert client.get("/api/v1/traces", params={"status": "error"}).json()["total"] == 3
    assert client.get("/api/v1/traces", params={"model": "m1"}).json()["total"] == 7
    assert client.get("/api/v1/traces", params={"model": "zzz"}).json()["total"] == 0
    assert client.get("/api/v1/traces", params={"q": "trace0003"}).json()["total"] == 1
    assert client.get("/api/v1/traces", params={"q": "%"}).json()["total"] == 0  # wildcard escaped
    assert client.get("/api/v1/traces", params={"limit": 9999}).status_code == 422
    asc = client.get("/api/v1/traces", params={"sort": "name", "order": "asc"}).json()["items"]
    assert len(asc) == 7


def test_tag_filter(client):
    evs = simple_trace()
    evs[0]["data"]["tags"] = ["prod"]
    post(client, evs)
    assert client.get("/api/v1/traces", params={"tag": "prod"}).json()["total"] == 1
    assert client.get("/api/v1/traces", params={"tag": "dev"}).json()["total"] == 0


def test_delete_removes_trace_and_artifacts(client, settings):
    post(client, simple_trace())
    files = [p for p in settings.artifacts_dir.rglob("*.gz")]
    assert files
    assert client.delete("/api/v1/traces/trace0001").status_code == 204
    assert client.get("/api/v1/traces/trace0001").status_code == 404
    assert not list(settings.artifacts_dir.rglob("*.gz"))
    assert client.delete("/api/v1/traces/trace0001").status_code == 404


def test_export_import_roundtrip_sanitized(client):
    evs = simple_trace()
    evs[1]["data"]["input"] = {"q": "hi", "password": "hunter2"}
    post(client, evs)
    raw = client.get("/api/v1/traces/trace0001/export").content
    doc = json.loads(raw)
    assert doc["format"] == "tracenest.bundle" and doc["sanitized"] and "hunter2" not in raw.decode()
    client.delete("/api/v1/traces/trace0001")
    r = client.post("/api/v1/import", content=raw)
    assert r.status_code == 201
    assert client.get("/api/v1/traces/trace0001/spans/aspan0001").json()["output"] == {"a": 1}
    assert client.post("/api/v1/import", content=raw).status_code == 400  # already exists


def test_import_rejects_garbage(client):
    for body in (b"not json", b"[]", json.dumps({"format": "x"}).encode(),
                 json.dumps({"format": "tracenest.bundle", "version": 99}).encode(),
                 json.dumps({"format": "tracenest.bundle", "version": 1, "trace": {}, "spans": []}).encode()):
        r = client.post("/api/v1/import", content=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_bundle"


def test_large_payload_limits(client, settings):
    big = "x" * (settings.max_request_bytes + 10)
    r = client.post("/api/v1/ingest/events", content=big, headers={"content-type": "application/json"})
    assert r.status_code == 413
    evs = simple_trace()
    evs[1]["data"]["input"] = {"blob": "y" * (settings.max_payload_bytes + 1000)}
    assert post(client, evs).status_code == 200
    inp = client.get("/api/v1/traces/trace0001/spans/aspan0001").json()["input"]
    assert inp["_truncated"] is True  # stored bounded, never unbounded


def test_projects_crud(client):
    r = client.post("/api/v1/projects", json={"name": "My Proj"})
    assert r.status_code == 201 and r.json()["slug"] == "my-proj"
    assert client.post("/api/v1/projects", json={"name": "My Proj"}).status_code == 409
    pid = r.json()["id"]
    assert client.patch(f"/api/v1/projects/{pid}", json={"description": "d"}).json()["description"] == "d"
    assert client.get("/api/v1/projects/my-proj").json()["id"] == pid
    assert client.get("/api/v1/projects/zzz").status_code == 404
    assert client.get("/api/v1/projects").json()["total"] == 2  # default + mine


def test_settings_patch_persists(client, settings):
    r = client.patch("/api/v1/settings", json={"retention_days": 30, "redaction": {"enabled": False}})
    assert r.json()["retention_days"] == 30 and r.json()["redaction"]["enabled"] is False
    assert json.loads(settings.config_file.read_text())["retention_days"] == 30
    assert client.patch("/api/v1/settings", json={"port": 1}).status_code == 422
    assert client.get("/api/v1/settings").json()["external_telemetry"] is False


def test_manual_trace_create(client):
    r = client.post("/api/v1/traces", json={"name": "manual", "project": "default"})
    assert r.status_code == 201 and r.json()["status"] == "running"


def test_unknown_api_path_is_json_404_and_spa_served(client):
    assert client.get("/api/v1/nothing").json()["error"]["code"] == "not_found"
    assert client.get("/some/ui/route").status_code == 200
    assert client.get("/..%2f..%2fetc/passwd").status_code in (200, 404)


def test_state_survives_restart(settings):
    from fastapi.testclient import TestClient

    from tracenest.api.app import create_app

    with TestClient(create_app(settings), base_url="http://127.0.0.1") as c:
        post(c, simple_trace())
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as c:
        assert c.get("/api/v1/traces/trace0001").json()["name"] == "wf"
        assert c.get("/api/v1/traces/trace0001/spans/aspan0001").json()["output"] == {"a": 1}


def test_trace_cannot_move_between_projects(client):
    post(client, simple_trace(), project="p1")
    r = post(client, simple_trace(prefix="b"), project="p2").json()
    assert r["accepted"] == 0 and r["rejected"]
