import json

from typer.testing import CliRunner

from tests.conftest import simple_trace
from tracenest.cli import app

runner = CliRunner()


def run(tmp_path, *args):
    return runner.invoke(app, [*args, "--data-dir", str(tmp_path)])


def test_version_and_config(tmp_path):
    assert "tracenest" in runner.invoke(app, ["version"]).output
    assert run(tmp_path, "config", "set", "port", "8123").exit_code == 0
    shown = json.loads(run(tmp_path, "config", "show").output)
    assert shown["port"] == 8123 and shown["host"] == "127.0.0.1"
    assert run(tmp_path, "config", "set", "bogus", "1").exit_code == 1


def test_projects_traces_export_import_delete(tmp_path):
    assert run(tmp_path, "projects", "create", "Demo App").exit_code == 0
    assert run(tmp_path, "projects", "create", "Demo App").exit_code == 1  # duplicate
    from tracenest.artifacts.store import ArtifactStore
    from tracenest.config import load_settings
    from tracenest.core.ingestion import IngestionService
    from tracenest.schemas.events import IngestRequest
    from tracenest.storage.database import Database

    s = load_settings(tmp_path)
    db = Database(s)
    IngestionService(db, ArtifactStore(s.artifacts_dir), s).ingest(
        IngestRequest.model_validate({"project": "demo-app", "events": simple_trace()}))
    db.dispose()
    out = run(tmp_path, "traces", "list").output
    assert "wf" in out and "trace0001" in out
    assert "root" in run(tmp_path, "traces", "show", "trace0001").output
    f = tmp_path / "out.json"
    assert run(tmp_path, "traces", "export", "trace0001", "-o", str(f)).exit_code == 0
    assert "sk-abcdefghijklmnopqrstuvwxyz123" not in f.read_text()
    assert run(tmp_path, "traces", "delete", "trace0001", "--yes").exit_code == 0
    assert run(tmp_path, "traces", "show", "trace0001").exit_code == 1
    assert run(tmp_path, "import", str(f)).exit_code == 0
    assert run(tmp_path, "import", str(f)).exit_code == 1
    bad = tmp_path / "bad.json"
    bad.write_text("nope")
    assert run(tmp_path, "import", str(bad)).exit_code == 1


def test_doctor_detects_corrupt_database(tmp_path):
    (tmp_path / "tracenest.db").write_bytes(b"this is not a sqlite database" * 100)
    r = run(tmp_path, "doctor")
    assert r.exit_code == 1 and "SQLite integrity" in r.output and "[!!]" in r.output
    r2 = run(tmp_path, "traces", "list")
    assert r2.exit_code == 1 and "corrupt" in (r2.output + str(r2.stderr if hasattr(r2, 'stderr') else ""))


def test_status_when_stopped(tmp_path):
    assert run(tmp_path, "status").exit_code == 1
    assert "not running" in run(tmp_path, "stop").output
