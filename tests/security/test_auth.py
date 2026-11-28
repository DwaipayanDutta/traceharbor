import pytest
from fastapi.testclient import TestClient

from tests.conftest import simple_trace
from tracenest.api.app import create_app
from tracenest.config import load_settings


@pytest.fixture()
def remote(tmp_path):
    s = load_settings(tmp_path / "d", host="0.0.0.0", allow_remote=True)  # noqa: S104
    with TestClient(create_app(s)) as c:
        yield c, s


def make_key(s, slug, scopes=("ingest", "read")):
    from sqlalchemy import select

    from tracenest.security.keys import generate_key
    from tracenest.storage.database import Database
    from tracenest.storage.models import APIKey, Project

    db = Database(s)
    with db.session() as sess:
        p = sess.scalar(select(Project).where(Project.slug == slug))
        if p is None:
            p = Project(name=slug, slug=slug)
            sess.add(p)
            sess.flush()
        plain, h = generate_key()
        sess.add(APIKey(project_id=p.id, key_hash=h, scopes=list(scopes)))
    db.dispose()
    return plain


def auth(k):
    return {"Authorization": f"Bearer {k}"}


def test_auth_required_when_exposed(remote):
    c, s = remote
    assert c.get("/api/v1/traces").status_code == 401
    assert c.post("/api/v1/ingest/events", json={}).status_code == 401
    assert c.get("/health").status_code == 200  # health stays open
    assert c.get("/api/v1/traces", headers=auth("tn_bogus")).status_code == 401


def test_project_isolation_and_scopes(remote):
    c, s = remote
    ka, kb = make_key(s, "proj-a"), make_key(s, "proj-b")
    ro = make_key(s, "proj-a", scopes=("read",))
    r = c.post("/api/v1/ingest/events", headers=auth(ka), json={"project": "proj-a", "events": simple_trace()})
    assert r.status_code == 200 and r.json()["accepted"] == 4
    # wrong project for key
    r = c.post("/api/v1/ingest/events", headers=auth(ka), json={"project": "proj-b", "events": simple_trace(prefix="z", trace_id="other0001")})
    assert r.status_code == 403
    # key B cannot see or read A's data (404, not 403)
    assert c.get("/api/v1/traces", headers=auth(kb)).json()["total"] == 0
    assert c.get("/api/v1/traces/trace0001", headers=auth(kb)).status_code == 404
    assert c.get("/api/v1/traces/trace0001", headers=auth(ka)).status_code == 200
    # read-only key cannot ingest; keys cannot delete or administer
    assert c.post("/api/v1/ingest/events", headers=auth(ro), json={"project": "proj-a", "events": simple_trace(trace_id="t2345678", prefix="q")}).status_code == 403
    assert c.delete("/api/v1/traces/trace0001", headers=auth(ka)).status_code == 403
    assert c.post("/api/v1/projects", headers=auth(ka), json={"name": "x"}).status_code == 403
    assert c.get("/api/v1/settings", headers=auth(ka)).status_code == 403
    # unknown projects are not auto-created in authenticated mode
    assert c.post("/api/v1/ingest/events", headers=auth(ka), json={"project": "nope", "events": simple_trace()}).status_code == 403


def test_keys_stored_hashed(remote):
    c, s = remote
    k = make_key(s, "proj-a")
    import sqlite3
    row = sqlite3.connect(s.data_dir / "tracenest.db").execute("select key_hash from api_keys").fetchone()
    assert k not in row[0] and len(row[0]) == 64


def test_shutdown_endpoint_requires_token(client):
    assert client.post("/api/v1/admin/shutdown").status_code == 403
    assert client.post("/api/v1/admin/shutdown", headers={"X-TraceNest-Token": "x"}).status_code == 403


def test_remote_bind_needs_explicit_opt_in(tmp_path):
    from tracenest.server import ServerError, preflight
    with pytest.raises(ServerError):
        preflight(load_settings(tmp_path, host="0.0.0.0"))  # noqa: S104


def test_import_is_data_only(client, tmp_path):
    import json
    # a "pickle-looking" or code-looking bundle is just rejected/stored as inert text
    evil = {"format": "tracenest.bundle", "version": 1, "project": "default",
            "trace": {"id": "evil0001x", "name": "__import__('os').system('echo pwned')", "started_at": "2026-01-01T00:00:00Z"},
            "spans": [{"id": "evilspan1", "name": "s", "started_at": "2026-01-01T00:00:00Z",
                       "output": {"__reduce__": "os.system"}}]}
    assert client.post("/api/v1/import", content=json.dumps(evil)).status_code == 201
    assert client.post("/api/v1/import", content=b"\x80\x04\x95pickle").status_code == 400
