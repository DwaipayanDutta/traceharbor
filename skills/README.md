# TraceHarbor Agent Skills — Instrument, Inspect and Debug AI Agent Workflows

Two independent, complementary Agent Skills for working with [TraceHarbor](https://github.com/DwaipayanDutta/traceharbor) (`0.4.0`):

| Skill | Purpose | Dependencies | Network / Server Required? |
|---|---|---|---|
| **`traceharbor-instrument`** | Read-only AST scan of a Python project + consent-gated manual instrumentation using TraceHarbor's Python SDK | Scanner is stdlib-only (`Python >= 3.11`). Optional `pip install traceharbor==0.4.0` to run traced code and view traces | Not for scanning; PyPI only if user approves installing `traceharbor==0.4.0` |
| **`traceharbor-forensics`** | Offline validation, diagnostics, loop/failure triage, and side-by-side comparison of exported `tracenest.bundle` v1 JSON files | Standard library only (`Python >= 3.11`) | No — 100% offline |

## How They Work Together

1. Use **`traceharbor-instrument`** when you have a Python AI-agent codebase and want to locate entry points, LLM calls, tool calls, concurrency boundaries, and streaming sites — then apply user-approved manual SDK instrumentation (`init`, `@observe`, `trace`, `start_span`, `set_model`, `set_usage`, `set_tool`, `flush`).
2. Use **`traceharbor-forensics`** once you have one or two exported TraceHarbor JSON bundles (`tracenest.bundle` v1) and want an evidence-backed investigation report (failure origin heuristic, time breakdown, slowest/top-token spans, repeated-input loops, orphans, stale-running checks, or trace-to-trace diffs) without installing TraceHarbor or running a backend server.

Either skill can be used on its own.

## Honest Scope Notes

- TraceHarbor `0.4.0` supports **manual Python SDK instrumentation**. It does **not** currently ship native automatic callback/listener/processor adapters for LangChain, LangGraph, CrewAI, OpenAI Agents SDK, or OTLP/OpenTelemetry ingestion.
- Deterministic code re-execution replay is **not** implemented in TraceHarbor `0.4.0` (only read-only `playback` and data-level `branch` override replay exist).
- Diagnostic findings produced by `analyze_bundle.py` distinguish observed facts, heuristic explanations, and unverified limitations — heuristics do not prove root cause.
- All file modifications, package installations, and server launches require explicit user approval.

## License

MIT — see `LICENSE.txt`.
