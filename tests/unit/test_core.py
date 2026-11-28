import math

import pytest

from tracenest.artifacts.store import ArtifactStore
from tracenest.config import ConfigError, load_settings, save_settings, set_dotted
from tracenest.core.graph import build_graph
from tracenest.core.serialization import bounded_json, to_jsonable
from tracenest.sdk.redaction import REDACTED, Redactor
from tracenest.sdk.sampling import Sampler


def test_redaction_keys_and_values_preserve_token_counts():
    r = Redactor()
    out = r.redact({"api_key": "x", "Authorization": "Bearer abcdefghijklmnopqrstuvwx", "total_tokens": 5,
                    "nested": [{"password": "p"}], "text": "key sk-abcdefghijklmnopqrstuv and more"})
    assert out["api_key"] == REDACTED and out["Authorization"] == REDACTED
    assert out["total_tokens"] == 5
    assert out["nested"][0]["password"] == REDACTED
    assert "sk-abcdefghijklmnopqrstuv" not in out["text"]


def test_redaction_disabled_and_custom_pattern():
    assert Redactor(enabled=False).redact({"password": "x"}) == {"password": "x"}
    assert "ACME-123" not in Redactor(patterns=[r"ACME-\d+"]).redact("id ACME-123")
    Redactor(patterns=["("])  # invalid regex must not raise


def test_to_jsonable_handles_hostile_values():
    class Boom:
        def __repr__(self):
            return "<boom>"

    cyc: dict = {}
    cyc["self"] = cyc
    out = to_jsonable({"nan": math.nan, "b": b"abc", "cyc": cyc, "obj": Boom(), 1: "int-key"})
    assert out["nan"] == "nan" and out["b"].startswith("<bytes") and out["cyc"]["self"] == "<circular reference>"
    assert out["obj"] == "<boom>" and out["1"] == "int-key"


def test_bounded_json_truncates():
    text = bounded_json({"x": "a" * 5000}, 1000)
    assert '"_truncated":true' in text


def test_sampler_extremes():
    assert all(Sampler(1.0).should_sample() for _ in range(20))
    assert not any(Sampler(0.0).should_sample() for _ in range(20))


def test_config_roundtrip_and_set(tmp_path):
    s = load_settings(tmp_path)
    s2 = set_dotted(s, "redaction.enabled", "false")
    save_settings(s2)
    assert load_settings(tmp_path).redaction.enabled is False
    with pytest.raises(ConfigError):
        set_dotted(s, "nope.key", "1")
    with pytest.raises(ConfigError):
        set_dotted(s, "port", "99999999")


def test_auth_required_only_for_remote_binds(tmp_path):
    assert not load_settings(tmp_path, host="127.0.0.1").auth_required
    assert load_settings(tmp_path, host="0.0.0.0").auth_required  # noqa: S104


def test_artifact_store_checksum_and_traversal(tmp_path):
    store = ArtifactStore(tmp_path / "a")
    key, sha, size = store.put(b'{"a":1}')
    assert store.get(key, sha) == b'{"a":1}' and size == 7
    from tracenest.artifacts.store import StorageError
    for bad in ("../../etc/passwd", "/abs/path", "aa/../../x.gz", "zz/notahexname.gz"):
        with pytest.raises(StorageError):
            store.get(bad)
    with pytest.raises(StorageError):
        store.put(b"x", "application/x-python-pickle")
    with pytest.raises(StorageError):
        store.get(key, "0" * 64)


class _S:
    def __init__(self, id, parent, **kw):
        self.id, self.parent_span_id = id, parent
        self.name, self.span_type, self.status = "n", "custom", "ok"
        self.duration_ms, self.started_at, self.error_type = 1.0, None, None


def test_graph_uses_only_observed_edges():
    g = build_graph([_S("a", None), _S("b", "a"), _S("c", "missing")])
    assert g["edges"] == [{"source": "a", "target": "b", "kind": "parent"}]
    assert g["orphan_span_ids"] == ["c"] and g["roots"] == ["a"]
