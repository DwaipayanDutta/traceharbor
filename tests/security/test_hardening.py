"""Regression tests for the 0.4.0 engineering audit (see docs/audit/ and docs/IMPROVEMENT_ROADMAP.md).

Each test is named after the finding it guards (TH-xxx).
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import simple_trace
from tests.security.test_auth import auth, make_key, remote  # noqa: F401  (fixture re-export)
from tracenest.api.app import create_app
from tracenest.config import load_settings

PROJECT_A = "proj-a"


def _ingest(c: TestClient, key: str, project: str = PROJECT_A, **kw) -> None:
    body = {"project": project, "events": simple_trace(**kw)}
    r = c.post("/api/v1/ingest/events", json=body, headers=auth(key))
    assert r.status_code == 200 and r.json()["accepted"] == 4, r.text


# --------------------------------------------------------------------------
# TH-001  Host / Origin validation (DNS rebinding and cross-site writes)
# --------------------------------------------------------------------------


def test_th001_dns_rebinding_host_is_rejected(client: TestClient) -> None:
    r = client.get("/api/v1/traces", headers={"Host": "rebind.evil.example:7331"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "host_not_allowed"


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:7331", "localhost:7331", "LOCALHOST", "[::1]:7331", "10.1.2.3:7331", "app.localhost"],
)
def test_th001_loopback_and_ip_literal_hosts_are_allowed(client: TestClient, host: str) -> None:
    assert client.get("/api/v1/health", headers={"Host": host}).status_code == 200


def test_th001_cross_origin_write_is_rejected(client: TestClient) -> None:
    # A "simple" cross-site POST (text/plain) needs no CORS preflight; the ingest route
    # parses the raw body, so without an Origin check any web page could write traces.
    body = json.dumps({"events": simple_trace()})
    r = client.post("/api/v1/ingest/events", content=body,
                    headers={"Origin": "https://evil.example", "Content-Type": "text/plain"})
    assert r.status_code == 403
    assert client.get("/api/v1/traces").json()["total"] == 0


def test_th001_null_origin_write_is_rejected(client: TestClient) -> None:
    r = client.post("/api/v1/ingest/events", content=json.dumps({"events": simple_trace()}),
                    headers={"Origin": "null", "Content-Type": "text/plain"})
    assert r.status_code == 403


def test_th001_same_origin_and_sdk_writes_still_work(client: TestClient) -> None:
    body = {"events": simple_trace()}
    same = client.post("/api/v1/ingest/events", json=body, headers={"Origin": "http://127.0.0.1:7331"})
    assert same.status_code == 200
    sdk = client.post("/api/v1/ingest/events", json={"events": simple_trace(trace_id="trace0002", prefix="b")})
    assert sdk.status_code == 200  # no Origin header at all (SDK / curl)


def test_th001_cross_origin_reads_are_not_blocked_by_origin_rule(client: TestClient) -> None:
    # Reads cannot be consumed cross-origin (same-origin policy); only unsafe methods are checked.
    assert client.get("/api/v1/health", headers={"Origin": "https://evil.example"}).status_code == 200


def test_th001_allowed_hosts_setting(tmp_path) -> None:
    s = load_settings(tmp_path / "d", allowed_hosts=["tracenest.internal"])
    with TestClient(create_app(s), base_url="http://127.0.0.1") as c:
        assert c.get("/api/v1/health", headers={"Host": "tracenest.internal:7331"}).status_code == 200
        assert c.get("/api/v1/health", headers={"Host": "other.internal"}).status_code == 403


def test_th001_host_guard_not_applied_when_api_keys_are_required(remote) -> None:  # noqa: F811
    c, _ = remote
    assert c.get("/health", headers={"Host": "tracenest.example.com"}).status_code == 200


# --------------------------------------------------------------------------
# TH-002  Read-only keys must not mutate evaluation / replay state
# --------------------------------------------------------------------------


def test_th002_read_only_key_cannot_mutate(remote) -> None:  # noqa: F811
    c, s = remote
    rw = make_key(s, PROJECT_A)
    ro = make_key(s, PROJECT_A, scopes=("read",))
    _ingest(c, rw)
    ev_id = c.post("/api/v1/evaluations", json={"name": "e", "evaluator_type": "exact_match"},
                   headers=auth(rw)).json()["id"]
    ds_id = c.post("/api/v1/datasets", json={"name": "d", "items": [{"input": 1}]},
                   headers=auth(rw)).json()["id"]
    rid = c.post("/api/v1/replays", json={"source_trace_id": "trace0001", "mode": "playback"},
                 headers=auth(rw)).json()["id"]

    attempts = [
        ("post", "/api/v1/evaluations", {"name": "x", "evaluator_type": "exact_match"}),
        ("post", "/api/v1/datasets", {"name": "x2"}),
        ("post", f"/api/v1/datasets/{ds_id}/items", {"input": 2}),
        ("post", "/api/v1/experiments", {"name": "x", "dataset_id": ds_id, "evaluator_ids": [ev_id]}),
        ("post", "/api/v1/replays", {"source_trace_id": "trace0001", "mode": "playback"}),
        ("post", f"/api/v1/replays/{rid}/cancel", None),
        ("delete", f"/api/v1/evaluations/{ev_id}", None),
        ("delete", f"/api/v1/datasets/{ds_id}", None),
    ]
    for method, url, body in attempts:
        r = c.request(method, url, json=body, headers=auth(ro))
        assert r.status_code == 403, (method, url, r.status_code)

    # ...while reading remains possible and nothing was changed
    for url in ("/api/v1/evaluations", "/api/v1/datasets", "/api/v1/experiments", "/api/v1/replays"):
        assert c.get(url, headers=auth(ro)).status_code == 200
    assert c.get(f"/api/v1/evaluations/{ev_id}", headers=auth(ro)).status_code == 200
    assert c.get(f"/api/v1/datasets/{ds_id}", headers=auth(ro)).status_code == 200


def test_th002_ingest_only_key_still_cannot_read_via_replay(remote) -> None:  # noqa: F811
    c, s = remote
    rw = make_key(s, PROJECT_A)
    wo = make_key(s, PROJECT_A, scopes=("ingest",))
    _ingest(c, rw)
    r = c.post("/api/v1/replays", json={"source_trace_id": "trace0001", "mode": "playback"},
               headers=auth(wo))
    assert r.status_code == 403


# --------------------------------------------------------------------------
# TH-003  Experiments must not evaluate traces of other projects
# --------------------------------------------------------------------------


def test_th003_experiment_cannot_read_another_projects_trace(remote) -> None:  # noqa: F811
    c, s = remote
    ka, kb = make_key(s, "proj-a"), make_key(s, "proj-b")
    _ingest(c, ka, "proj-a")
    ds = c.post("/api/v1/datasets", json={"name": "d", "items": [{"input": "x", "expected_output": "zzz"}]},
                headers=auth(kb)).json()["id"]
    ev = c.post("/api/v1/evaluations", json={"name": "e", "evaluator_type": "exact_match"},
                headers=auth(kb)).json()["id"]
    body = {"name": "steal", "dataset_id": ds, "evaluator_ids": [ev], "trace_ids": ["trace0001"]}
    r = c.post("/api/v1/experiments", json=body, headers=auth(kb))
    assert r.status_code == 404, r.text
    assert '"a": 1' not in r.text  # the victim's output must not be echoed in a failure reason


def test_th003_unknown_trace_ids_do_not_reveal_existence(remote) -> None:  # noqa: F811
    c, s = remote
    ka, kb = make_key(s, "proj-a"), make_key(s, "proj-b")
    _ingest(c, ka, "proj-a")
    ds = c.post("/api/v1/datasets", json={"name": "d", "items": [{"input": "x"}]}, headers=auth(kb)).json()["id"]
    ev = c.post("/api/v1/evaluations", json={"name": "e", "evaluator_type": "exact_match"},
                headers=auth(kb)).json()["id"]

    def attempt(tid: str) -> int:
        return c.post("/api/v1/experiments", headers=auth(kb),
                      json={"name": "n", "dataset_id": ds, "evaluator_ids": [ev], "trace_ids": [tid]}).status_code

    assert attempt("trace0001") == attempt("doesnotexist1") == 404


def test_th003_own_trace_is_still_evaluated(remote) -> None:  # noqa: F811
    c, s = remote
    ka = make_key(s, "proj-a")
    _ingest(c, ka, "proj-a")
    ds = c.post("/api/v1/datasets", json={"name": "d", "items": [{"input": "x", "expected_output": {"a": 1}}]},
                headers=auth(ka)).json()["id"]
    ev = c.post("/api/v1/evaluations", json={"name": "e", "evaluator_type": "exact_match"},
                headers=auth(ka)).json()["id"]
    r = c.post("/api/v1/experiments", headers=auth(ka),
               json={"name": "n", "dataset_id": ds, "evaluator_ids": [ev], "trace_ids": ["trace0001"]})
    assert r.status_code == 201
    assert r.json()["summary"]["pass_count"] == 1


# --------------------------------------------------------------------------
# TH-004  llm_judge must only talk to a loopback Ollama endpoint
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254", "http://evil.example:11434", "http://10.0.0.5:11434",
     "file:///etc/passwd", "http://localhost.evil.example", "http://127.0.0.1@evil.example/"],
)
def test_th004_llm_judge_rejects_non_loopback_endpoint(client: TestClient, url: str) -> None:
    r = client.post("/api/v1/evaluations",
                    json={"name": "j", "evaluator_type": "llm_judge", "configuration": {"ollama_url": url}})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("url", ["http://localhost:11434", "http://127.0.0.1:11434/", "http://[::1]:11434"])
def test_th004_llm_judge_accepts_loopback_endpoint(client: TestClient, url: str) -> None:
    r = client.post("/api/v1/evaluations",
                    json={"name": "j", "evaluator_type": "llm_judge", "configuration": {"ollama_url": url}})
    assert r.status_code == 201, r.text


def test_th004_llm_judge_runtime_refuses_stored_non_loopback_endpoint(monkeypatch) -> None:
    httpx = pytest.importorskip("httpx")
    from tracenest.core import evaluation

    calls: list[object] = []

    def boom(*a, **k):
        calls.append(a)
        raise AssertionError("must not be called")

    monkeypatch.setattr(httpx, "post", boom)
    score = evaluation.run_evaluation("llm_judge", {"ollama_url": "http://169.254.169.254"}, {})
    assert not calls
    assert score.passed is False and "loopback" in score.reason


# --------------------------------------------------------------------------
# TH-005  Cross-project leakage in /stats/facets (environment names)
# --------------------------------------------------------------------------


def test_th005_facets_do_not_leak_other_projects_environments(remote) -> None:  # noqa: F811
    c, s = remote
    ka, kb = make_key(s, "proj-a"), make_key(s, "proj-b")
    r = c.post("/api/v1/ingest/events", headers=auth(ka),
               json={"project": "proj-a", "environment": "secret-prod-env", "events": simple_trace()})
    assert r.status_code == 200
    mine = c.get("/api/v1/stats/facets", headers=auth(ka)).json()
    theirs = c.get("/api/v1/stats/facets", headers=auth(kb)).json()
    assert mine["environments"] == ["secret-prod-env"]
    assert theirs["environments"] == []


# --------------------------------------------------------------------------
# TH-006  Paging parameters are validated on every list endpoint
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/v1/replays", "/api/v1/evaluations", "/api/v1/datasets", "/api/v1/experiments"])
def test_th006_list_endpoints_validate_paging(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200
    assert client.get(path, params={"limit": 500, "offset": 0}).status_code == 200
    assert client.get(path, params={"limit": 0}).status_code == 422
    assert client.get(path, params={"limit": 100000}).status_code == 422
    assert client.get(path, params={"offset": -1}).status_code == 422


# --------------------------------------------------------------------------
# TH-007  Redaction must not stop at the depth limit
# --------------------------------------------------------------------------


def test_th007_redactor_does_not_leak_secrets_beyond_depth_limit() -> None:
    from tracenest.sdk.redaction import Redactor

    root: dict = {}
    cur = root
    for _ in range(20):
        nxt: dict = {}
        cur["n"] = nxt
        cur = nxt
    cur["password"] = "hunter2-very-secret"
    cur["note"] = "sk-abcdefghijklmnopqrstuvwxyz123"
    text = json.dumps(Redactor().redact(root))
    assert "hunter2" not in text
    assert "sk-abcdef" not in text


def test_th007_shallow_structures_are_unchanged() -> None:
    from tracenest.sdk.redaction import Redactor

    out = Redactor().redact({"a": {"b": [1, "x", {"c": None}]}, "total_tokens": 5})
    assert out == {"a": {"b": [1, "x", {"c": None}]}, "total_tokens": 5}
