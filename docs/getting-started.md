# Getting started

```bash
pip install traceharbor      # or install the wheel from dist/
tracenest doctor             # optional health check
tracenest start              # dashboard on http://127.0.0.1:7331
python examples/basic-python/main.py
```

Troubleshooting
- *Port in use*: `tracenest start --port 8000`. TraceHarbor tells you whether the port is held by another TraceHarbor or another program.
- *Corrupt database*: `tracenest doctor` reports it; restore a backup or move `~/.tracenest/tracenest.db` aside.
- *Server stuck*: `tracenest stop --force` (only signals a process whose `/health` reports the recorded PID).
- *No traces appear*: call `tracenest.flush()` before a short script exits and check `tracenest.diagnostics()`.
- *UI missing*: `doctor` shows "Bundled web UI: missing" if the wheel was built without `frontend` output.
