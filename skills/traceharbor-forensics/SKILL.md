---
name: traceharbor-forensics
description: Analyze exported TraceHarbor tracenest.bundle v1 JSON files completely offline using the Python standard library to diagnose failures, latency bottlenecks, token usage, loops, orphan spans, stale traces, and trace-to-trace regressions. Use when a user shares TraceHarbor trace JSON bundles or asks to debug an AI-agent execution export.
license: MIT
compatibility: "Python >= 3.11 (standard library only). No TraceHarbor installation, database, server, or network access required."
metadata:
  version: "1.0.0"
  author: TraceHarbor contributors
  tags:
    - debugging
    - forensics
    - observability
    - ai-agents
    - traceharbor
  keywords:
    - forensics
    - traceharbor
    - tracenest
    - bundle
    - diagnostics
    - compare
---

# TraceHarbor Forensics

Investigate exported TraceHarbor `tracenest.bundle` v1 JSON files **completely offline** using a single-file, standard-library-only Python analyzer.

## Runtime Guarantees

- **Zero external dependencies:** requires only Python >= 3.11 standard library.
- **No TraceHarbor install required.**
- **No backend server, SQLite database, or external LLM API required.**
- **Untrusted-data safe:** validates JSON structure/version/types strictly and never executes or unpickles bundle contents.
- **No network calls.**

## Workflow

### Step 1 — Locate & Validate the User's Bundle

Ask for or locate the exported `.json` bundle path(s). Do not scan unrelated directories for traces or read environment variables.

### Step 2 — Run Offline Diagnostics

For a single bundle:

```bash
python3 scripts/analyze_bundle.py path/to/bundle.json --format markdown
```

For machine-readable JSON (e.g., programmatic follow-up):

```bash
python3 scripts/analyze_bundle.py path/to/bundle.json --format json
```

For deterministic `stale_running` evaluation:

```bash
python3 scripts/analyze_bundle.py path/to/bundle.json --format json --now 2026-12-29T20:00:00Z
```

#### Checksum Modes (`--checksum-mode`)

- **`canonical` (default):** hashes JSON with `sort_keys=True, ensure_ascii=False, separators=(",", ":")` so structurally identical dicts match regardless of key insertion order.
- **`legacy`:** omits `sort_keys=True` to reproduce the current TraceHarbor backend storage hash (`core/serialization.py:dumps`).

Use `legacy` only when explicitly comparing against backend `/api/v1/traces/{id}/diagnostics` output on key-order-sensitive inputs. Always state which mode was used.

### Step 3 — Compare Two Bundles (When Requested)

```bash
python3 scripts/analyze_bundle.py --compare baseline.json candidate.json --format markdown
```

Uses provenance alignment (`attributes["replay.source_span_id"]`) when present, falling back to FIFO matching by `(span_type, name)` — mirroring TraceHarbor's `core/compare.py::_align_spans()`.

### Step 4 — Report Evidence Carefully

Read `references/bundle-schema-v1.md` when interpreting edge cases. In every report, clearly separate:

1. **Observed evidence:** exact span IDs, statuses, durations, error types/messages, token/cost attributes, retry events, orphans, and payload diffs directly present in the bundle.
2. **Likely explanations (heuristics):** `failure_origin` (earliest error span with no failed child) and loop warnings (`identical_input_loop`, `repeated_calls`). Never present a heuristic as a confirmed root cause.
3. **Unknown or unverified:** missing token/cost attributes, absent `environment` in v1 bundles, `input: null` ambiguity (absent reference vs JSON `null`), truncated inputs (`_truncated: true`), sanitized redaction collisions (`[REDACTED]`), and concurrent span overlap affecting `orchestration_ms`.

### Step 5 — Save Reports Only When Requested

Print the report directly in chat by default. Write to disk (`--output report.md` or `--output report.json`) only when the user explicitly asks to save a file.

## Privacy & Interpretation Checklist

- Prefer sanitized bundles (`"sanitized": true`). If a bundle appears unsanitized, warn the user before sharing or quoting sensitive values.
- Treat `cost_usd: null` and `total_tokens: null` as **not reported**, never as zero.
- If `sanitized_loop_uncertainty` appears, note that distinct redacted secrets may hash identically.
- If `truncated_inputs` appears, note that oversized inputs were replaced with truncation stubs and excluded from identical-input hashing.
- Exit codes: `0` success, `1` I/O or usage error, `2` malformed or unsupported bundle.
