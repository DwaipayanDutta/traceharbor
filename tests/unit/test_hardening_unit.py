"""Regression tests for the 0.4.0 engineering audit: configuration, CLI and storage integrity."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from tests.api.test_replays import _ingest as ingest_replay_trace
from tracenest.cli import app
from tracenest.config import ConfigError, load_settings, set_dotted

# --------------------------------------------------------------------------
# TH-008  Invalid log level must be rejected before it is persisted
# --------------------------------------------------------------------------


def test_th008_invalid_log_level_is_a_config_error(tmp_path) -> None:
    with pytest.raises(ConfigError):
        load_settings(tmp_path, log_level="verbose")


def test_th008_log_level_is_normalised(tmp_path) -> None:
    assert load_settings(tmp_path, log_level="debug").log_level == "DEBUG"
    assert load_settings(tmp_path, log_level="warn").log_level == "WARNING"


def test_th008_config_set_rejects_invalid_log_level(tmp_path) -> None:
    s = load_settings(tmp_path)
    with pytest.raises(ConfigError):
        set_dotted(s, "log_level", "verbose")


def test_th008_patch_settings_rejects_invalid_log_level(client: TestClient) -> None:
    assert client.patch("/api/v1/settings", json={"log_level": "verbose"}).status_code == 422
    ok = client.patch("/api/v1/settings", json={"log_level": "debug"})
    assert ok.status_code == 200 and ok.json()["log_level"] == "DEBUG"


def test_th008_server_still_starts_after_valid_patch(client: TestClient, settings) -> None:
    client.patch("/api/v1/settings", json={"log_level": "warning"})
    assert load_settings(settings.data_dir).log_level == "WARNING"


# --------------------------------------------------------------------------
# TH-009  Bad environment values produce ConfigError, not a traceback
# --------------------------------------------------------------------------


def test_th009_invalid_env_value_is_a_config_error(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TRACENEST_PORT", "eighty")
    with pytest.raises(ConfigError, match="TRACENEST_PORT"):
        load_settings(tmp_path)


def test_th009_allowed_hosts_env_is_parsed(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TRACENEST_ALLOWED_HOSTS", "a.internal, b.internal ,,")
    assert load_settings(tmp_path).allowed_hosts == ["a.internal", "b.internal"]


def test_th009_cli_reports_bad_env_cleanly(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TRACENEST_PORT", "eighty")
    r = CliRunner().invoke(app, ["config", "show", "--data-dir", str(tmp_path)])
    assert r.exit_code == 1
    assert "TRACENEST_PORT" in r.output and "Traceback" not in r.output


# --------------------------------------------------------------------------
# TH-010  Masking of database credentials
# --------------------------------------------------------------------------


def test_th010_public_dict_masks_password_containing_at_sign(tmp_path) -> None:
    s = load_settings(tmp_path, database_url="postgresql://user:p@ss@db.example/trace")
    assert s.public_dict()["database_url"] == "postgresql://***@db.example/trace"


# --------------------------------------------------------------------------
# TH-011  CLI API keys only accept known scopes
# --------------------------------------------------------------------------


def test_th011_keys_create_rejects_unknown_scope(tmp_path) -> None:
    runner = CliRunner()
    base = ["--data-dir", str(tmp_path)]
    assert runner.invoke(app, ["projects", "create", "Demo", *base]).exit_code == 0
    bad = runner.invoke(app, ["keys", "create", "demo", "--scope", "admin", *base])
    assert bad.exit_code == 1 and "scope" in bad.output.lower()
    good = runner.invoke(app, ["keys", "create", "demo", "--scope", "read", *base])
    assert good.exit_code == 0 and "tn_" in good.output


# --------------------------------------------------------------------------
# TH-012  Deleting a source trace must not corrupt its branch replays
# --------------------------------------------------------------------------


def _branch(client: TestClient) -> str:
    ingest_replay_trace(client)
    ov = [{"span_id": "rspan0002", "override_type": "output", "value": {"result": 5}}]
    r = client.post("/api/v1/replays", json={"source_trace_id": "replay_trace_01", "mode": "branch",
                                              "overrides": ov})
    assert r.status_code == 201, r.text
    return str(r.json()["replay_trace_id"])


def _details(client: TestClient, trace_id: str) -> dict[str, dict]:
    items = client.get(f"/api/v1/traces/{trace_id}/spans").json()["items"]
    return {s["name"]: client.get(f"/api/v1/traces/{trace_id}/spans/{s['id']}").json() for s in items}


def test_th012_deleting_source_keeps_branch_payloads(client: TestClient) -> None:
    branch = _branch(client)
    before = _details(client, branch)
    assert before["agent"]["input"] == {"query": "What is 2+2?"}
    assert client.delete("/api/v1/traces/replay_trace_01").status_code == 204
    after = _details(client, branch)
    assert after["agent"]["input"] == {"query": "What is 2+2?"}
    assert after["agent"]["output"] == {"answer": "4"}
    assert after["calculator"]["input"] == {"expression": "2+2"}
    assert after["calculator"]["output"] == {"result": 5}  # the override itself


def test_th012_chain_of_deletions_keeps_data_until_last_owner_is_gone(client: TestClient, settings) -> None:
    ingest_replay_trace(client)
    ov = [{"span_id": "rspan0002", "override_type": "output", "value": {"result": 5}}]
    b1 = client.post("/api/v1/replays", json={"source_trace_id": "replay_trace_01", "mode": "branch",
                                              "overrides": ov}).json()["replay_trace_id"]
    b2 = client.post("/api/v1/replays", json={"source_trace_id": "replay_trace_01", "mode": "branch",
                                              "overrides": ov}).json()["replay_trace_id"]
    assert client.delete("/api/v1/traces/replay_trace_01").status_code == 204
    assert _details(client, b1)["agent"]["input"] == {"query": "What is 2+2?"}
    assert client.delete(f"/api/v1/traces/{b1}").status_code == 204
    assert _details(client, b2)["agent"]["input"] == {"query": "What is 2+2?"}
    assert client.delete(f"/api/v1/traces/{b2}").status_code == 204
    files = [p for p in (settings.artifacts_dir).rglob("*.gz")]
    assert files == []  # nothing is orphaned once every owner is deleted


def test_th012_plain_delete_still_removes_artifacts(client: TestClient, settings) -> None:
    ingest_replay_trace(client)
    assert list(settings.artifacts_dir.rglob("*.gz"))
    assert client.delete("/api/v1/traces/replay_trace_01").status_code == 204
    assert list(settings.artifacts_dir.rglob("*.gz")) == []


def test_th012_export_of_branch_after_source_deleted_has_payloads(client: TestClient) -> None:
    branch = _branch(client)
    client.delete("/api/v1/traces/replay_trace_01")
    bundle = json.loads(client.get(f"/api/v1/traces/{branch}/export").content)
    agent = next(s for s in bundle["spans"] if s["name"] == "agent")
    assert agent["input"] == {"query": "What is 2+2?"}


# --------------------------------------------------------------------------
# TH-016  Warn when the server is exposed without authentication
# --------------------------------------------------------------------------


def test_th016_security_warning_only_for_unauthenticated_remote_bind(tmp_path) -> None:
    from tracenest.server import security_warnings

    assert security_warnings(load_settings(tmp_path)) == []
    assert security_warnings(load_settings(tmp_path, host="0.0.0.0", allow_remote=True)) == []  # noqa: S104
    risky = load_settings(tmp_path, host="0.0.0.0", allow_remote=True, require_auth=False)  # noqa: S104
    assert "authentication disabled" in security_warnings(risky)[0]
