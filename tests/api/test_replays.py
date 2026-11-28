"""Tests for the replay engine and /api/v1/replays endpoints."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.security.test_auth import auth, make_key

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ingest(client: TestClient, trace_id: str = "replay_trace_01", prefix: str = "r",
            headers: dict | None = None) -> None:
    """Ingest a minimal trace with agent + tool spans."""
    sid_agent = f"{prefix}span0001"
    sid_tool = f"{prefix}span0002"
    p = prefix.ljust(4, "0")  # pad prefix to ensure event_ids are >= 8 chars
    events = [
        {"event_id": f"{p}_ev_001", "type": "trace.start", "trace_id": trace_id,
         "span_id": None, "timestamp": "2026-01-01T10:00:00Z",
         "data": {"name": "agent-workflow"}},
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
    r = client.post("/api/v1/ingest/events", json={"events": events},
                    headers=headers or {})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Playback
# ---------------------------------------------------------------------------

def test_playback_creates_session(client: TestClient) -> None:
    _ingest(client)
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "replay_trace_01",
        "mode": "playback",
    })
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["status"] == "completed"
    assert data["mode"] == "playback"
    assert data["source_trace_id"] == "replay_trace_01"
    assert data["replay_trace_id"] is None


def test_playback_result_has_safety_notice(client: TestClient) -> None:
    _ingest(client, "rb_trace_02", "rb")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "rb_trace_02",
        "mode": "playback",
    })
    assert r.status_code == 201
    result = r.json()["result"]
    assert "RECONSTRUCTED PLAYBACK" in result["safety_notice"]
    assert result["span_count"] == 2  # agent + tool


def test_playback_timeline_ordered(client: TestClient) -> None:
    _ingest(client, "rb_trace_03", "rc")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "rb_trace_03",
        "mode": "playback",
    })
    result = r.json()["result"]
    tl = result["timeline"]
    assert len(tl) == 2
    offsets = [item["offset_ms"] for item in tl if item["offset_ms"] is not None]
    assert offsets == sorted(offsets)


def test_playback_warns_about_external_tool_spans(client: TestClient) -> None:
    _ingest(client, "rb_trace_04", "rd")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "rb_trace_04",
        "mode": "playback",
    })
    result = r.json()["result"]
    # tool span type is in _EXTERNAL_TYPES
    assert any("external side effects" in w for w in result["warnings"])


def test_playback_missing_trace_returns_404(client: TestClient) -> None:
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "nonexistent_trace",
        "mode": "playback",
    })
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Branch replay
# ---------------------------------------------------------------------------

def test_branch_replay_creates_branch_trace(client: TestClient) -> None:
    _ingest(client, "br_trace_01", "ba")
    # get span id
    spans = client.get("/api/v1/traces/br_trace_01/spans?limit=100").json()["items"]
    tool_span = next(s for s in spans if s["span_type"] == "tool")

    r = client.post("/api/v1/replays", json={
        "source_trace_id": "br_trace_01",
        "mode": "branch",
        "overrides": [
            {"span_id": tool_span["id"], "override_type": "output", "value": {"result": 99}},
        ],
    })
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["status"] == "completed"
    assert data["replay_trace_id"] is not None


def test_branch_replay_does_not_modify_source(client: TestClient) -> None:
    _ingest(client, "br_trace_02", "bb")
    spans_before = client.get("/api/v1/traces/br_trace_02/spans?limit=100").json()["items"]
    tool_span = next(s for s in spans_before if s["span_type"] == "tool")

    client.post("/api/v1/replays", json={
        "source_trace_id": "br_trace_02",
        "mode": "branch",
        "overrides": [
            {"span_id": tool_span["id"], "override_type": "output", "value": {"result": 42}},
        ],
    })

    # Source trace spans must be unchanged
    spans_after = client.get("/api/v1/traces/br_trace_02/spans?limit=100").json()["items"]
    for sb, sa in zip(
        sorted(spans_before, key=lambda s: s["id"]),
        sorted(spans_after, key=lambda s: s["id"]),
        strict=False,
    ):
        assert sb["id"] == sa["id"]


def test_branch_replay_diff_shows_override(client: TestClient) -> None:
    _ingest(client, "br_trace_03", "bc")
    spans = client.get("/api/v1/traces/br_trace_03/spans?limit=100").json()["items"]
    tool_span = next(s for s in spans if s["span_type"] == "tool")

    r = client.post("/api/v1/replays", json={
        "source_trace_id": "br_trace_03",
        "mode": "branch",
        "overrides": [
            {"span_id": tool_span["id"], "override_type": "output", "value": {"result": 7}},
        ],
    })
    replay_id = r.json()["id"]

    diff = client.get(f"/api/v1/replays/{replay_id}/diff").json()
    assert diff["replay_id"] == replay_id
    overridden = [s for s in diff["spans"] if s["override_applied"]]
    assert len(overridden) == 1
    assert overridden[0]["output_changed"] is True


def test_branch_replay_requires_overrides(client: TestClient) -> None:
    _ingest(client, "br_trace_04", "bd")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "br_trace_04",
        "mode": "branch",
        "overrides": [],
    })
    assert r.status_code == 422


def test_branch_replay_unknown_span_fails(client: TestClient) -> None:
    _ingest(client, "br_trace_05", "be")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "br_trace_05",
        "mode": "branch",
        "overrides": [
            {"span_id": "nonexistent_span_id_xxxx", "override_type": "output", "value": {}},
        ],
    })
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "failed"
    assert "not found in source trace" in (data["error_message"] or "")


# ---------------------------------------------------------------------------
# Deterministic mode — blocked
# ---------------------------------------------------------------------------

def test_deterministic_mode_is_blocked(client: TestClient) -> None:
    _ingest(client, "det_trace_01", "dt")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "det_trace_01",
        "mode": "deterministic",
    })
    assert r.status_code == 201
    data = r.json()
    assert data["status"] == "failed"
    assert "not yet available" in (data["error_message"] or "")


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------

def test_cancel_pending_replay_not_possible_after_completion(client: TestClient) -> None:
    """POST /api/v1/replays runs synchronously; completed replays cannot be cancelled."""
    _ingest(client, "can_trace_01", "ca")
    r = client.post("/api/v1/replays", json={
        "source_trace_id": "can_trace_01",
        "mode": "playback",
    })
    replay_id = r.json()["id"]

    cancel = client.post(f"/api/v1/replays/{replay_id}/cancel")
    assert cancel.status_code == 409  # already completed


# ---------------------------------------------------------------------------
# List and get
# ---------------------------------------------------------------------------

def test_list_replays(client: TestClient) -> None:
    _ingest(client, "list_trace_01", "la")
    client.post("/api/v1/replays", json={"source_trace_id": "list_trace_01", "mode": "playback"})
    client.post("/api/v1/replays", json={"source_trace_id": "list_trace_01", "mode": "playback"})

    r = client.get("/api/v1/replays?source_trace_id=list_trace_01")
    data = r.json()
    assert data["total"] >= 2
    assert len(data["items"]) >= 2


def test_get_replay(client: TestClient) -> None:
    _ingest(client, "get_trace_01", "ga")
    r = client.post("/api/v1/replays", json={"source_trace_id": "get_trace_01", "mode": "playback"})
    replay_id = r.json()["id"]

    r2 = client.get(f"/api/v1/replays/{replay_id}")
    assert r2.status_code == 200
    assert r2.json()["id"] == replay_id


def test_get_replay_not_found(client: TestClient) -> None:
    r = client.get("/api/v1/replays/nonexistent_replay_id")
    assert r.status_code == 404


def test_diff_on_playback_replay_fails(client: TestClient) -> None:
    _ingest(client, "diff_trace_01", "df")
    r = client.post("/api/v1/replays", json={"source_trace_id": "diff_trace_01", "mode": "playback"})
    replay_id = r.json()["id"]
    r2 = client.get(f"/api/v1/replays/{replay_id}/diff")
    assert r2.status_code == 422


# ---------------------------------------------------------------------------
# Project isolation
# ---------------------------------------------------------------------------

def test_replay_project_isolation(tmp_path) -> None:
    """Replay sessions from project A must not be visible to project B."""
    from tracenest.api.app import create_app
    from tracenest.config import load_settings

    s = load_settings(tmp_path / "iso", host="0.0.0.0", allow_remote=True)  # noqa: S104
    ka = make_key(s, "iso-alpha")
    kb = make_key(s, "iso-beta")

    with TestClient(create_app(s)) as c:
        # Ingest a trace into alpha
        events = [
            {"event_id": "iso0_ev001", "type": "trace.start", "trace_id": "iso_trace_aa",
             "span_id": None, "timestamp": "2026-01-01T00:00:00Z",
             "data": {"name": "wf"}},
            {"event_id": "iso0_ev002", "type": "span.start", "trace_id": "iso_trace_aa",
             "span_id": "iso_span_aa", "timestamp": "2026-01-01T00:00:00Z",
             "data": {"name": "step", "span_type": "agent", "input": {}}},
            {"event_id": "iso0_ev003", "type": "span.end", "trace_id": "iso_trace_aa",
             "span_id": "iso_span_aa", "timestamp": "2026-01-01T00:00:01Z",
             "data": {"status": "ok", "duration_ms": 1000}},
            {"event_id": "iso0_ev004", "type": "trace.end", "trace_id": "iso_trace_aa",
             "span_id": None, "timestamp": "2026-01-01T00:00:01Z",
             "data": {"status": "ok", "duration_ms": 1000}},
        ]
        ingest_r = c.post("/api/v1/ingest/events",
                          json={"project": "iso-alpha", "events": events},
                          headers=auth(ka))
        assert ingest_r.status_code == 200, ingest_r.text

        # Alpha can create a replay
        ra = c.post("/api/v1/replays",
                    json={"source_trace_id": "iso_trace_aa", "mode": "playback"},
                    headers=auth(ka))
        assert ra.status_code == 201, ra.text

        # Beta cannot see that replay
        rb = c.get(f"/api/v1/replays/{ra.json()['id']}", headers=auth(kb))
        assert rb.status_code == 404

        # Beta cannot create a replay of alpha's trace
        rc = c.post("/api/v1/replays",
                    json={"source_trace_id": "iso_trace_aa", "mode": "playback"},
                    headers=auth(kb))
        assert rc.status_code == 404
