"""Tests for the evaluation engine and /api/v1/evaluations|datasets|experiments."""

from __future__ import annotations

from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ingest(client: TestClient, trace_id: str = "eval_trace_01", prefix: str = "e") -> None:
    p = prefix.ljust(4, "0")
    sid_agent = f"{p}span0001"
    sid_tool = f"{p}span0002"
    events = [
        {"event_id": f"{p}_ev_001", "type": "trace.start", "trace_id": trace_id,
         "span_id": None, "timestamp": "2026-01-01T10:00:00Z",
         "data": {"name": "eval-workflow"}},
        {"event_id": f"{p}_ev_002", "type": "span.start", "trace_id": trace_id,
         "span_id": sid_agent, "timestamp": "2026-01-01T10:00:00Z",
         "data": {"name": "agent", "span_type": "agent",
                  "input": {"query": "What is 2+2?"}}},
        {"event_id": f"{p}_ev_003", "type": "span.start", "trace_id": trace_id,
         "span_id": sid_tool, "timestamp": "2026-01-01T10:00:01Z",
         "data": {"name": "calculator", "span_type": "tool", "parent_span_id": sid_agent,
                  "input": {"expression": "2+2"}}},
        {"event_id": f"{p}_ev_004", "type": "span.end", "trace_id": trace_id,
         "span_id": sid_tool, "timestamp": "2026-01-01T10:00:02Z",
         "data": {"status": "ok", "duration_ms": 1000, "output": {"result": 4}}},
        {"event_id": f"{p}_ev_005", "type": "span.end", "trace_id": trace_id,
         "span_id": sid_agent, "timestamp": "2026-01-01T10:00:03Z",
         "data": {"status": "ok", "duration_ms": 3000, "output": {"answer": "4"}}},
        {"event_id": f"{p}_ev_006", "type": "trace.end", "trace_id": trace_id,
         "span_id": None, "timestamp": "2026-01-01T10:00:03Z",
         "data": {"status": "ok", "duration_ms": 3000}},
    ]
    r = client.post("/api/v1/ingest/events", json={"events": events})
    assert r.status_code == 200, r.text


def _make_evaluator(client: TestClient, ev_type: str = "exact_match", config: dict | None = None) -> str:
    r = client.post("/api/v1/evaluations", json={
        "name": f"test-{ev_type}",
        "evaluator_type": ev_type,
        "configuration": config or {},
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _make_dataset(client: TestClient, items: list | None = None) -> str:
    items = items or [{"input": "What is 2+2?", "expected_output": "4"}]
    r = client.post("/api/v1/datasets", json={"name": "test-dataset", "items": items})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------------------------
# Evaluator CRUD
# ---------------------------------------------------------------------------

def test_create_evaluator(client: TestClient) -> None:
    r = client.post("/api/v1/evaluations", json={
        "name": "exact-check",
        "evaluator_type": "exact_match",
        "configuration": {"field": "actual_output"},
    })
    assert r.status_code == 201
    data = r.json()
    assert data["name"] == "exact-check"
    assert data["evaluator_type"] == "exact_match"
    assert "id" in data


def test_list_evaluators(client: TestClient) -> None:
    _make_evaluator(client, "contains", {"substring": "hello"})
    r = client.get("/api/v1/evaluations")
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_get_evaluator(client: TestClient) -> None:
    ev_id = _make_evaluator(client, "regex", {"pattern": r"\d+"})
    r = client.get(f"/api/v1/evaluations/{ev_id}")
    assert r.status_code == 200
    assert r.json()["id"] == ev_id


def test_delete_evaluator(client: TestClient) -> None:
    ev_id = _make_evaluator(client)
    r = client.delete(f"/api/v1/evaluations/{ev_id}")
    assert r.status_code == 204
    assert client.get(f"/api/v1/evaluations/{ev_id}").status_code == 404


def test_invalid_evaluator_type_rejected(client: TestClient) -> None:
    r = client.post("/api/v1/evaluations", json={
        "name": "bad",
        "evaluator_type": "hack_the_planet",
        "configuration": {},
    })
    assert r.status_code == 422


def test_evaluator_config_missing_required_key(client: TestClient) -> None:
    """Creating an evaluator without its required config key must return 422."""
    r = client.post("/api/v1/evaluations", json={
        "name": "missing-pattern",
        "evaluator_type": "regex",
        "configuration": {},  # 'pattern' required
    })
    assert r.status_code == 422
    assert "pattern" in r.json()["error"]["message"]


def test_evaluator_config_contains_missing_substring(client: TestClient) -> None:
    r = client.post("/api/v1/evaluations", json={
        "name": "missing-substring",
        "evaluator_type": "contains",
        "configuration": {},  # 'substring' required
    })
    assert r.status_code == 422
    assert "substring" in r.json()["error"]["message"]


def test_evaluator_config_valid_is_accepted(client: TestClient) -> None:
    r = client.post("/api/v1/evaluations", json={
        "name": "valid-regex",
        "evaluator_type": "regex",
        "configuration": {"pattern": r"\d+"},
    })
    assert r.status_code == 201


def test_custom_python_config_accepted_but_execution_disabled(client: TestClient) -> None:
    """Creating custom_python with 'code' key succeeds; execution returns disabled error."""
    ev_id = _make_evaluator(client, "custom_python", {"code": "score=1.0\npassed=True\nreason='ok'"})
    # Verify it was created successfully
    r = client.get(f"/api/v1/evaluations/{ev_id}")
    assert r.status_code == 200
    assert r.json()["evaluator_type"] == "custom_python"


def test_custom_python_config_missing_code_rejected(client: TestClient) -> None:
    """custom_python without 'code' key must be rejected at creation."""
    r = client.post("/api/v1/evaluations", json={
        "name": "no-code",
        "evaluator_type": "custom_python",
        "configuration": {},  # 'code' required
    })
    assert r.status_code == 422
    assert "code" in r.json()["error"]["message"]


# ---------------------------------------------------------------------------
# Dataset CRUD
# ---------------------------------------------------------------------------

def test_create_dataset_with_items(client: TestClient) -> None:
    r = client.post("/api/v1/datasets", json={
        "name": "qa-dataset",
        "items": [
            {"input": "What is 2+2?", "expected_output": "4"},
            {"input": "What is 3+3?", "expected_output": "6"},
        ],
    })
    assert r.status_code == 201
    data = r.json()
    assert data["name"] == "qa-dataset"
    assert data["item_count"] == 2
    assert len(data["items"]) == 2


def test_list_datasets(client: TestClient) -> None:
    _make_dataset(client)
    r = client.get("/api/v1/datasets")
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_get_dataset_with_items(client: TestClient) -> None:
    ds_id = _make_dataset(client, [{"input": "q1", "expected_output": "a1"}])
    r = client.get(f"/api/v1/datasets/{ds_id}")
    assert r.status_code == 200
    data = r.json()
    assert data["id"] == ds_id
    assert len(data["items"]) == 1
    assert data["items"][0]["input"] == "q1"


def test_add_item_to_dataset(client: TestClient) -> None:
    ds_id = _make_dataset(client, [])
    r = client.post(f"/api/v1/datasets/{ds_id}/items", json={
        "input": "new question",
        "expected_output": "new answer",
    })
    assert r.status_code == 201
    item = r.json()
    assert item["input"] == "new question"


def test_delete_dataset(client: TestClient) -> None:
    ds_id = _make_dataset(client)
    r = client.delete(f"/api/v1/datasets/{ds_id}")
    assert r.status_code == 204
    assert client.get(f"/api/v1/datasets/{ds_id}").status_code == 404


def test_dataset_404(client: TestClient) -> None:
    assert client.get("/api/v1/datasets/doesnotexist").status_code == 404


# ---------------------------------------------------------------------------
# Experiments
# ---------------------------------------------------------------------------

def test_experiment_exact_match_no_traces(client: TestClient) -> None:
    """Experiment without trace_ids still runs; actual_output is None."""
    ev_id = _make_evaluator(client, "contains", {"substring": "2+2"})
    ds_id = _make_dataset(client, [{"input": "What is 2+2?", "expected_output": "4"}])
    r = client.post("/api/v1/experiments", json={
        "name": "offline-eval",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
    })
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "completed"
    assert data["summary"]["total_results"] == 1


def test_experiment_with_trace(client: TestClient) -> None:
    """Pair trace with dataset item; evaluate actual output vs expected."""
    _ingest(client, "eval_exp_01", "ea")
    ev_id = _make_evaluator(client, "contains", {"substring": "4", "field": "actual_output"})
    ds_id = _make_dataset(client, [{"input": "What is 2+2?", "expected_output": "4"}])
    r = client.post("/api/v1/experiments", json={
        "name": "live-eval",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
        "trace_ids": ["eval_exp_01"],
    })
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "completed"
    assert len(data["results"]) == 1


def test_experiment_latency_evaluator(client: TestClient) -> None:
    _ingest(client, "eval_lat_01", "el")
    ev_id = _make_evaluator(client, "latency_threshold", {"max_ms": 10000})
    ds_id = _make_dataset(client, [{"input": "q", "expected_output": "a"}])
    r = client.post("/api/v1/experiments", json={
        "name": "latency-check",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
        "trace_ids": ["eval_lat_01"],
    })
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "completed"
    result = data["results"][0]
    assert result["passed"] is True


def test_experiment_tool_call_correctness(client: TestClient) -> None:
    _ingest(client, "eval_tool_01", "et")
    ev_id = _make_evaluator(client, "tool_call_correctness",
                             {"expected_tools": ["calculator"], "require_all": True})
    ds_id = _make_dataset(client, [{"input": "q", "expected_output": "a"}])
    r = client.post("/api/v1/experiments", json={
        "name": "tool-check",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
        "trace_ids": ["eval_tool_01"],
    })
    assert r.status_code == 201
    data = r.json()
    result = data["results"][0]
    assert result["passed"] is True


def test_experiment_custom_python_is_disabled(client: TestClient) -> None:
    """custom_python evaluator is disabled; experiment result must be failed with explanation."""
    ev_id = _make_evaluator(client, "custom_python", {
        "code": "score = 1.0\npassed = True\nreason = 'custom check'"
    })
    ds_id = _make_dataset(client, [{"input": "What is 2+2?", "expected_output": "4"}])
    r = client.post("/api/v1/experiments", json={
        "name": "custom-eval",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
    })
    assert r.status_code == 201
    data = r.json()
    result = data["results"][0]
    assert result["passed"] is False
    assert "disabled" in result["reason"].lower()
    assert result["score"] == 0.0


def test_experiment_summary_stats(client: TestClient) -> None:
    ev_id = _make_evaluator(client, "contains", {"substring": "NOMATCH"})
    ds_id = _make_dataset(client, [
        {"input": "q1", "expected_output": "a1"},
        {"input": "q2", "expected_output": "a2"},
    ])
    r = client.post("/api/v1/experiments", json={
        "name": "stats-eval",
        "dataset_id": ds_id,
        "evaluator_ids": [ev_id],
    })
    assert r.status_code == 201
    summary = r.json()["summary"]
    assert summary["total_results"] == 2
    assert summary["pass_count"] == 0
    assert summary["fail_count"] == 2


def test_experiment_no_valid_evaluators_fails(client: TestClient) -> None:
    ds_id = _make_dataset(client)
    r = client.post("/api/v1/experiments", json={
        "name": "bad-eval",
        "dataset_id": ds_id,
        "evaluator_ids": ["nonexistent_ev_id"],
    })
    assert r.status_code == 404


def test_experiment_missing_dataset_fails(client: TestClient) -> None:
    ev_id = _make_evaluator(client)
    r = client.post("/api/v1/experiments", json={
        "name": "bad",
        "dataset_id": "doesnotexist",
        "evaluator_ids": [ev_id],
    })
    assert r.status_code == 404


def test_list_experiments(client: TestClient) -> None:
    ev_id = _make_evaluator(client)
    ds_id = _make_dataset(client)
    client.post("/api/v1/experiments", json={
        "name": "list-test", "dataset_id": ds_id, "evaluator_ids": [ev_id],
    })
    r = client.get("/api/v1/experiments")
    assert r.status_code == 200
    assert r.json()["total"] >= 1


def test_get_experiment(client: TestClient) -> None:
    ev_id = _make_evaluator(client, "required_fields", {"fields": ["answer"]})
    ds_id = _make_dataset(client, [{"input": "q", "expected_output": {"answer": "yes"}}])
    r = client.post("/api/v1/experiments", json={
        "name": "get-test", "dataset_id": ds_id, "evaluator_ids": [ev_id],
    })
    exp_id = r.json()["id"]
    r2 = client.get(f"/api/v1/experiments/{exp_id}")
    assert r2.status_code == 200
    assert r2.json()["id"] == exp_id
    assert len(r2.json()["results"]) >= 1


def test_get_experiment_404(client: TestClient) -> None:
    assert client.get("/api/v1/experiments/doesnotexist").status_code == 404
