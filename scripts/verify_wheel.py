"""Build the wheel/sdist and verify it in a *fresh* virtual environment.

Steps: build -> inspect contents -> install into clean venv -> `tracenest start`
-> load dashboard + assets -> call API -> create trace with SDK -> stop ->
restart -> verify persistence. Exits non-zero on any failure.
"""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*cmd: str, **kw) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd))
    return subprocess.run(cmd, check=True, text=True, capture_output=True, **kw)  # noqa: S603


def get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as r:  # noqa: S310
        return r.read()


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="tn-verify-"))
    dist = work / "dist"
    run(sys.executable, "-m", "build", "--outdir", str(dist), str(ROOT))
    wheel = next(dist.glob("*.whl"))
    sdist = next(dist.glob("*.tar.gz"))
    names = zipfile.ZipFile(wheel).namelist()
    for need in ("tracenest/web/dist/index.html", "tracenest/storage/migrations/env.py",
                 "tracenest/storage/migrations/script.py.mako", "tracenest/storage/migrations/versions/0001_initial_schema.py"):
        assert need in names, f"wheel is missing {need}"
    assert any(n.startswith("tracenest/web/dist/assets/") and n.endswith(".js") for n in names), "no JS in wheel"
    assert any(n.startswith("tracenest/web/dist/assets/") and n.endswith(".css") for n in names), "no CSS in wheel"
    print("wheel contents OK:", wheel.name, "| sdist:", sdist.name)

    venv = work / "venv"
    run(sys.executable, "-m", "venv", str(venv))
    py = str(venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python"))
    run(py, "-m", "pip", "install", "-q", str(wheel))
    cli = [py, "-m", "tracenest"]
    data = work / "data"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    base = ["--data-dir", str(data)]

    print(run(*cli, "doctor", *base, "--port", str(port), cwd=str(work)).stdout)
    print(run(*cli, "start", "--detach", "--no-browser", "--port", str(port), *base, cwd=str(work)).stdout)
    try:
        html = get(url + "/").decode()
        assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html)
        assert any(a.endswith(".js") for a in assets) and any(a.endswith(".css") for a in assets), html
        for a in assets:
            assert get(url + a), a
        assert json.loads(get(url + "/api/v1/health"))["status"] == "ok"

        sdk_code = (
            "from tracenest import init, observe, flush\n"
            f"init(project='acceptance-test', endpoint='{url}', data_dir=r'{work / 'sdkbuf'}')\n"
            "@observe(name='sample-agent')\n"
            "def sample_agent():\n    return 'Hello from TraceHarbor'\n"
            "assert sample_agent() == 'Hello from TraceHarbor'\nassert flush(10)\n"
        )
        run(py, "-c", sdk_code, cwd=str(work))
        traces = json.loads(get(url + "/api/v1/traces?project=acceptance-test"))
        assert [t["name"] for t in traces["items"]] == ["sample-agent"], traces
        tid = traces["items"][0]["id"]
        print(run(*cli, "stop", *base).stdout)

        print(run(*cli, "start", "--detach", "--no-browser", "--port", str(port), *base, cwd=str(work)).stdout)
        again = json.loads(get(f"{url}/api/v1/traces/{tid}"))
        assert again["name"] == "sample-agent", "trace lost after restart"
        print(run(*cli, "status", *base).stdout)
    finally:
        subprocess.run([*cli, "stop", "--force", *base], check=False, capture_output=True)  # noqa: S603
    print("ALL WHEEL CHECKS PASSED")
    shutil.copytree(dist, ROOT / "dist", dirs_exist_ok=True)


if __name__ == "__main__":
    main()
