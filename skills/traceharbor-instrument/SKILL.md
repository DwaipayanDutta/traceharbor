---
name: traceharbor-instrument
description: Inspect a Python AI-agent repository with a read-only stdlib AST scanner and guide consent-gated manual TraceHarbor SDK instrumentation (entry points, LLM calls, tools, threads, and streaming). Use when a user asks to add TraceHarbor/tracenest observability or find where to instrument Python agent code.
license: MIT
compatibility: "Python >= 3.11. Scanner script uses the standard library only. Optional: pip install traceharbor==0.4.0 (also installs server/CLI deps) to execute traced code or run the local UI/server."
metadata:
  version: "1.0.0"
  author: TraceHarbor contributors
  tags:
    - observability
    - tracing
    - python
    - ai-agents
    - traceharbor
  keywords:
    - instrument
    - traceharbor
    - tracenest
    - ast-scanner
    - sdk
---

# TraceHarbor Instrument

Inspect a Python AI-agent project, locate instrumentation candidates using a read-only standard-library AST scanner, propose minimal manual instrumentation using verified TraceHarbor `0.4.0` SDK APIs, and apply changes **only after explicit user approval**.

## What TraceHarbor `0.4.0` Supports (and Does Not Support)

- **Supported:** Manual Python SDK instrumentation (`init`, `@observe`, `trace`, `start_span`, `set_model`, `set_usage`, `set_tool`, `add_event`, `add_link`, `flush`, `shutdown`, `diagnostics`).
- **Not currently implemented:** Native automatic callback/listener/processor adapters for **LangChain**, **LangGraph**, **CrewAI**, **OpenAI Agents SDK**, or **OTLP/OpenTelemetry ingestion**. Use manual wrapping recipes from `references/sdk-cheatsheet.md`.

## Non-Negotiable Safety & Consent Rules

1. **Never** execute, import, or evaluate code from the target project during inspection.
2. **Never** run `pip install` automatically. Ask for explicit user consent before installing `traceharbor==0.4.0` (and explain that the full distribution also installs server/CLI dependencies: `fastapi`, `uvicorn`, `typer`, `pydantic`, `sqlalchemy`, `alembic`).
3. **Never** modify project source files without showing the proposed edits and obtaining explicit user approval.
4. **Never** start a TraceHarbor server (`tracenest start`) without explicit user approval.
5. **Never** send trace data to external endpoints or print environment-variable values.
6. Respect privacy: flag sensitive parameter/variable hints and recommend `@observe(capture_input=False)` or `ignore_args=(...)` where needed.

## Workflow

### Step 1 — Run the Read-Only AST Scanner

Run `scripts/scan_agent_repo.py` against the target project root (requires only Python >= 3.11 stdlib; no `traceharbor` install required):

```bash
python3 scripts/scan_agent_repo.py /path/to/project
```

Optional flags: `--max-file-bytes` (default `1048576`), `--max-files` (default `500`), `--output scan.json`.

The scanner emits `tracenest.scan` v1 JSON containing only relative paths, line ranges, symbol names, import strings, matched AST signal labels, confidence levels, risk flags, and skipped files. It never emits raw source lines, string literals, or default values.

### Step 2 — Present Findings Honestly

Summarize findings in three separate categories:

1. **AST-confirmed structural signals:** functions, async functions, generators, `__main__` guards, imports, known call shapes, concurrency primitives, existing `tracenest` calls, and sensitive-name hints.
2. **AI-inferred semantics** *(only after reading permitted source files)*: which entrypoint represents the user workflow, which `invoke`/`stream` calls are actually LLM calls, and where token usage lives on response objects.
3. **Unverified runtime behaviour:** dynamic dispatch, runtime tool registries, actual framework execution order, and whether `flush()` runs on every exit path.

Explicitly treat framework imports as **signals**, not proof of runtime execution. Note that the module name `agents` is reported as `openai_agents_possible` because unrelated local packages may share it.

### Step 3 — Propose an Instrumentation Strategy

Read `references/sdk-cheatsheet.md` and propose the smallest effective change set:

- One `init(project=..., environment=...)` at startup (plus `pricing={...}` **only** for models whose exact rates the user confirms).
- Root `trace("workflow_name")` around top-level runs.
- `@observe(name=..., span_type="agent" | "tool" | "retriever")` on key functions.
- `start_span(..., span_type="llm")` around LLM calls so `span.set_model(...)` and `span.set_usage(...)` record model/tokens accurately.
- `contextvars.copy_context().run(...)` or explicit `parent=span.context` at thread/executor boundaries (`contextvar_thread_loss` risk flag).
- Manual output/usage accumulation around streaming/generator loops (`@observe` does not capture yielded chunks).
- `capture_input=False` or `ignore_args=(...)` for functions flagged with `sensitive_param_hint:*` or `sensitive_var_hint:*`.
- `flush()` before short-lived scripts exit.

Do **not** invent native framework callback classes or automatic token capture.

### Step 4 — Ask for Consent Before Installing or Editing

Ask the user clearly:
- Whether to install `traceharbor==0.4.0` (noting it pulls server/CLI dependencies; no packages are bundled in this skill).
- Which exact files and edits they approve applying.

### Step 5 — Apply Approved Changes & Review

Apply only approved edits. Double-check:
- Return values and exception propagation are preserved.
- No hardcoded API keys or endpoints pointing outside localhost unless explicitly chosen by the user.
- Every short-lived entry path calls `flush()`.

### Step 6 — Verify (With User Approval)

Offer verification commands (run only with approval):
- Run the user's existing tests (before `init()`, TraceHarbor SDK calls are no-ops; if the server is down, batches buffer to `<data_dir>/sdk-buffer`).
- Optionally run `tracenest doctor` and `tracenest start --detach --no-browser` to inspect captured traces at `http://127.0.0.1:7331`.
- Export a trace with `tracenest traces export <trace_id> -o trace.json` if the user wants to analyze it offline with `traceharbor-forensics`.
