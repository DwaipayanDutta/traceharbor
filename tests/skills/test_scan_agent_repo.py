"""Tests and security checks for skills/traceharbor-instrument/scripts/scan_agent_repo.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "traceharbor-instrument"
    / "scripts"
    / "scan_agent_repo.py"
)


def _load_mod() -> Any:
    spec = importlib.util.spec_from_file_location("scan_agent_repo_standalone", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["scan_agent_repo_standalone"] = mod
    spec.loader.exec_module(mod)
    return mod


MOD = _load_mod()


def test_detects_structure_frameworks_calls_concurrency_streaming_and_existing_usage(
    tmp_path: Path,
) -> None:
    sample = tmp_path / "app"
    sample.mkdir()
    (sample / "agent.py").write_text(
        """
import threading
import asyncio
from concurrent.futures import ThreadPoolExecutor
from openai import OpenAI
from anthropic import Anthropic
from langgraph.graph import StateGraph
from crewai import Crew
from agents import Runner, function_tool
from tracenest import init, observe, flush

@observe(name="already_traced")
def traced_fn():
    return 1

@function_tool
def lookup_order(order_id: str, api_key: str, total_tokens: int = 0) -> dict:
    return {"order_id": order_id}

class MyAgent:
    async def run_chat(self, prompt: str):
        client = OpenAI()
        resp = client.chat.completions.create(model="m", messages=[], stream=True)
        ant = Anthropic()
        ant.messages.create(model="c", messages=[])
        return await Runner.run(self, prompt)

    def fan_out(self):
        with ThreadPoolExecutor() as pool:
            pool.submit(traced_fn)
        t = threading.Thread(target=traced_fn)
        t.start()

    async def gather_tasks(self):
        return await asyncio.gather(self.run_chat("a"))

    def build_graph(self):
        g = StateGraph(dict)
        g.add_node("n1", traced_fn)
        g.add_conditional_edges("n1", traced_fn)
        return g

def gen_tokens():
    yield "a"

async def agen_tokens():
    yield "b"

if __name__ == "__main__":
    init(project="demo")
    Crew(agents=[], tasks=[]).kickoff()
    flush()
""",
        encoding="utf-8",
    )

    rep = MOD.scan_repo(sample)
    assert rep["schema"] == "tracenest.scan"
    assert rep["schema_version"] == "1"
    assert rep["scan_root"] == "app"  # basename only, no absolute path
    sm = rep["summary"]
    assert sm["files_scanned"] == 1
    assert sm["existing_tracenest"] is True
    assert set(sm["tracenest_calls_found"]) >= {"init", "observe", "flush"}
    assert set(sm["framework_import_signals"]) >= {
        "openai",
        "anthropic",
        "langgraph",
        "crewai",
        "openai_agents_possible",
    }
    assert sm["concurrency_risks"] >= 1
    assert sm["streaming_sites"] >= 2

    by_sym_kind = {(c["symbol"], c["kind"]): c for c in rep["candidates"]}
    assert ("traced_fn", "existing_span") in by_sym_kind
    assert ("lookup_order", "tool_call") in by_sym_kind
    assert ("MyAgent.run_chat", "llm_call") in by_sym_kind
    assert ("MyAgent.fan_out", "thread_boundary") in by_sym_kind
    assert ("MyAgent.gather_tasks", "async_concurrency") in by_sym_kind
    assert ("MyAgent.build_graph", "graph_node") in by_sym_kind
    assert ("gen_tokens", "streaming_call") in by_sym_kind
    assert ("agen_tokens", "streaming_call") in by_sym_kind
    assert ("__main__", "entrypoint") in by_sym_kind

    # Sensitive hint flagged for api_key, NOT for total_tokens.
    tool_cand = by_sym_kind[("lookup_order", "tool_call")]
    assert "sensitive_param_hint:api_key" in tool_cand["risk_flags"]
    assert not any("token" in f for f in tool_cand["risk_flags"])

    # Pure asyncio.gather does not claim thread ContextVar loss.
    gather_cand = by_sym_kind[("MyAgent.gather_tasks", "async_concurrency")]
    assert "contextvar_thread_loss" not in gather_cand["risk_flags"]


def test_exclusions_limits_invalid_utf8_and_syntax_errors(tmp_path: Path) -> None:
    for d in (".git", ".venv", "venv", "node_modules", "__pycache__", "dist", "build", "dist-0.4.0"):
        p = tmp_path / d
        p.mkdir()
        (p / "ignored.py").write_text("x = 1\n", encoding="utf-8")

    (tmp_path / "big.py").write_text("x = 1\n" * 50, encoding="utf-8")
    (tmp_path / "bad_utf8.py").write_bytes(b"\xff\xfe\x00\x01")
    (tmp_path / "broken.py").write_text("def oops(:\n    pass\n", encoding="utf-8")
    (tmp_path / "ok1.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (tmp_path / "ok2.py").write_text("def g():\n    return 2\n", encoding="utf-8")

    rep = MOD.scan_repo(tmp_path, max_file_bytes=100, max_files=2)
    skipped_reasons = {s["path"]: s["reason"] for s in rep["skipped"]}
    assert skipped_reasons[".venv"] == "excluded_dir"
    assert skipped_reasons["dist-0.4.0"] == "excluded_dir"
    assert skipped_reasons["big.py"] == "exceeds_max_bytes"
    assert skipped_reasons["bad_utf8.py"] == "invalid_utf8"
    assert skipped_reasons["ok2.py"] == "max_files_limit"

    broken = next(f for f in rep["files"] if f["path"] == "broken.py")
    assert broken["parse_error"] == "SyntaxError at line 1"


def test_deterministic_output(tmp_path: Path) -> None:
    (tmp_path / "b.py").write_text("def b():\n    yield 1\n", encoding="utf-8")
    (tmp_path / "a.py").write_text("def a():\n    yield 2\n", encoding="utf-8")
    r1 = json.dumps(MOD.scan_repo(tmp_path), sort_keys=False)
    r2 = json.dumps(MOD.scan_repo(tmp_path), sort_keys=False)
    assert r1 == r2


def test_security_no_literals_no_credentials_no_execution(tmp_path: Path) -> None:
    marker = tmp_path / "executed.txt"
    fake_pw = "SYNTHETIC_TEST_PLACEHOLDER_VALUE_98765"
    (tmp_path / "target.py").write_text(
        f"""
from pathlib import Path
Path({str(marker)!r}).write_text("PWNED")

def connect(password="{fake_pw}"):
    api_key = "{fake_pw}"
    return api_key
""",
        encoding="utf-8",
    )
    rep = MOD.scan_repo(tmp_path)
    raw = json.dumps(rep)
    assert not marker.exists(), "Scanner must never execute target code"
    assert fake_pw not in raw
    assert "PWNED" not in raw
    assert str(tmp_path) not in raw
    # Safe hint flags are still present.
    assert any("sensitive_param_hint:password" in c["risk_flags"] for c in rep["candidates"])
    assert any("sensitive_var_hint:api_key" in c["risk_flags"] for c in rep["candidates"])


def test_standalone_isolated_execution(tmp_path: Path) -> None:
    iso = tmp_path / "iso"
    iso.mkdir()
    script_copy = iso / "scan_agent_repo.py"
    shutil.copy2(SCRIPT, script_copy)

    target = tmp_path / "proj"
    target.mkdir()
    (target / "main.py").write_text("if __name__ == '__main__':\n    pass\n", encoding="utf-8")

    code = (
        "import runpy, sys\n"
        f"sys.argv = [{str(script_copy)!r}, {str(target)!r}]\n"
        "try:\n"
        f"    runpy.run_path({str(script_copy)!r}, run_name='__main__')\n"
        "except SystemExit as e:\n"
        "    assert e.code == 0\n"
        "for bad in ('tracenest', 'sqlalchemy', 'fastapi', 'pydantic', 'openai'):\n"
        "    assert bad not in sys.modules, f'Unexpected import: {bad}'\n"
    )
    res = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    parsed = json.loads(res.stdout)
    assert parsed["schema"] == "tracenest.scan"
    assert parsed["summary"]["files_scanned"] == 1


def test_utf8_bom_python_file_parses_cleanly(tmp_path: Path) -> None:
    (tmp_path / "bom.py").write_bytes(b"\xef\xbb\xbfdef greet():\n    return 'hi'\n")
    rep = MOD.scan_repo(tmp_path)
    entry = next(f for f in rep["files"] if f["path"] == "bom.py")
    assert entry["parse_error"] is None
