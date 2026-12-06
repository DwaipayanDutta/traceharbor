"""Evaluation engine: built-in evaluators and experiment runner.

Evaluator types
---------------
exact_match           Compare actual output to expected (string or JSON equality).
contains              Check if output contains a substring.
regex                 Check if output matches a regular expression.
json_schema           Validate output against a JSON Schema (uses jsonschema if available).
required_fields       Check that a JSON output dict contains all required keys.
numeric_threshold     Check that a numeric value falls within a specified range.
latency_threshold     Check that trace duration is within an acceptable limit.
tool_call_correctness Check that the expected tool calls were made during the trace.
custom_python         Evaluate using user-supplied Python code in a restricted sandbox.
llm_judge             Optional Ollama-based LLM-as-judge (local only, never cloud).

Safety rules
------------
* custom_python runs with restricted __builtins__; no import, open, exec, eval.
* llm_judge only calls a local Ollama endpoint; no cloud APIs.
* No external calls are made except for llm_judge's optional Ollama call.
* No Python objects are executed, pickled, or unpickled from stored data.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest.artifacts.store import ArtifactStore
from tracenest.core.tracing import read_artifact
from tracenest.storage.models import (
    DatasetItem,
    Evaluation,
    EvaluationResult,
    Experiment,
    Span,
    Trace,
)


@dataclass
class EvalScore:
    score: float  # 0.0 – 1.0
    passed: bool
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Field extraction helpers
# ---------------------------------------------------------------------------

def _extract_field(value: Any, path: str) -> Any:
    """Navigate a dotted path into nested dicts/lists."""
    for part in path.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, (list, tuple)) and part.isdigit():
            idx = int(part)
            value = value[idx] if idx < len(value) else None
        else:
            return None
    return value


def _to_str(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# Built-in evaluators
# ---------------------------------------------------------------------------

def _exact_match(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    field_path = config.get("field", "actual_output")
    case_sensitive = bool(config.get("case_sensitive", True))
    actual = _extract_field(ctx, field_path)
    expected = ctx.get("expected_output")
    if actual is None and expected is None:
        return EvalScore(1.0, True, "both values are None")
    a = _to_str(actual)
    e = _to_str(expected)
    if not case_sensitive:
        a, e = a.lower(), e.lower()
    passed = a == e
    return EvalScore(
        1.0 if passed else 0.0, passed,
        "exact match" if passed else f"expected {e[:80]!r}, got {a[:80]!r}",
    )


def _contains(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    substring = str(config.get("substring", ""))
    field_path = config.get("field", "actual_output")
    case_sensitive = bool(config.get("case_sensitive", True))
    value = _to_str(_extract_field(ctx, field_path))
    needle = substring if case_sensitive else substring.lower()
    haystack = value if case_sensitive else value.lower()
    passed = needle in haystack
    return EvalScore(
        1.0 if passed else 0.0, passed,
        f"found {substring!r}" if passed else f"{substring!r} not in output",
    )


def _regex(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    pattern = config.get("pattern", "")
    field_path = config.get("field", "actual_output")
    flags = 0
    for fname in config.get("flags", []):
        flags |= getattr(re, fname, 0)
    value = _to_str(_extract_field(ctx, field_path))
    try:
        m = re.search(pattern, value, flags)
    except re.error as exc:
        return EvalScore(0.0, False, f"invalid regex: {exc}")
    passed = m is not None
    return EvalScore(
        1.0 if passed else 0.0, passed,
        f"pattern {pattern!r} matched" if passed else f"pattern {pattern!r} not found",
    )


def _json_schema(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    schema = config.get("schema", {})
    field_path = config.get("field", "actual_output")
    value = _extract_field(ctx, field_path)
    try:
        import jsonschema  # type: ignore[import-untyped]
        try:
            jsonschema.validate(value, schema)
            return EvalScore(1.0, True, "schema valid")
        except jsonschema.ValidationError as exc:
            return EvalScore(0.0, False, str(exc.message)[:200])
    except ImportError:
        pass
    # Fallback: check "required" and top-level "type" only.
    if not isinstance(value, dict):
        t = schema.get("type")
        if t:
            type_map: dict[str, Any] = {
                "string": str, "number": (int, float), "boolean": bool,
                "array": list, "object": dict, "null": type(None),
            }
            expected_type = type_map.get(t)
            if expected_type and not isinstance(value, expected_type):
                return EvalScore(0.0, False, f"expected type {t}, got {type(value).__name__}")
        return EvalScore(1.0, True, "schema check (basic)")
    required: list[str] = schema.get("required", [])
    missing = [k for k in required if k not in value]
    if missing:
        return EvalScore(0.0, False, f"missing required fields: {missing}")
    return EvalScore(1.0, True, "schema check (basic) passed")


def _required_fields(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    fields: list[str] = config.get("fields", [])
    field_path = config.get("field", "actual_output")
    value = _extract_field(ctx, field_path)
    if not isinstance(value, dict):
        return EvalScore(0.0, False, f"output is not a dict (got {type(value).__name__})")
    present = [f for f in fields if f in value]
    score = len(present) / len(fields) if fields else 1.0
    passed = score == 1.0
    missing = [f for f in fields if f not in value]
    return EvalScore(
        score, passed,
        "all required fields present" if passed else f"missing: {missing}",
        {"present": present, "missing": missing},
    )


def _numeric_threshold(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    field_path = config.get("field_path", "actual_output")
    min_val = config.get("min")
    max_val = config.get("max")
    value = _extract_field(ctx, field_path)
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return EvalScore(0.0, False, f"value {value!r} is not numeric")
    if min_val is not None and num < float(min_val):
        return EvalScore(0.0, False, f"{num} < min {min_val}")
    if max_val is not None and num > float(max_val):
        return EvalScore(0.0, False, f"{num} > max {max_val}")
    if min_val is not None and max_val is not None:
        lo, hi = float(min_val), float(max_val)
        score = (num - lo) / (hi - lo) if hi != lo else 1.0
        score = max(0.0, min(1.0, score))
    else:
        score = 1.0
    return EvalScore(score, True, f"{num} in range [{min_val}, {max_val}]")


def _latency_threshold(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    max_ms = float(config.get("max_ms") or 0)
    warn_ms = float(config.get("warn_ms") or (max_ms * 0.8 if max_ms else 0))
    duration = ctx.get("duration_ms")
    if duration is None:
        return EvalScore(1.0, True, "no duration recorded (skipped)")
    ms = float(duration)
    if max_ms and ms > max_ms:
        return EvalScore(0.0, False, f"{ms:.0f}ms exceeds max {max_ms:.0f}ms")
    if warn_ms and ms > warn_ms and max_ms > warn_ms:
        score = 1.0 - (ms - warn_ms) / (max_ms - warn_ms)
        return EvalScore(max(0.0, score), True, f"{ms:.0f}ms near limit (warn at {warn_ms:.0f}ms)")
    return EvalScore(1.0, True, f"{ms:.0f}ms within limit")


def _tool_call_correctness(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    expected_tools: list[str] = config.get("expected_tools", [])
    require_all: bool = bool(config.get("require_all", True))
    span_names: list[str] = ctx.get("span_names", [])
    span_types: list[str] = ctx.get("span_types", [])
    tool_calls = [
        span_names[i] for i, t in enumerate(span_types) if t in ("tool", "tool_call")
    ]
    if not expected_tools:
        return EvalScore(1.0, True, "no expected tools specified")
    matched = [t for t in expected_tools if t in tool_calls]
    score = len(matched) / len(expected_tools)
    passed = score == 1.0 if require_all else score > 0
    missing = [t for t in expected_tools if t not in matched]
    return EvalScore(
        score, passed,
        "all expected tools called" if passed else f"missing tools: {missing}",
        {"matched": matched, "missing": missing, "tool_calls": tool_calls},
    )


_CUSTOM_PYTHON_DISABLED_REASON = (
    "custom_python evaluator is disabled. "
    "Restricting __builtins__ is not a security sandbox: "
    "arbitrary Python execution requires process-level isolation "
    "(separate process, time/memory/filesystem/network limits) "
    "that is not yet implemented. "
    "Use a different evaluator type (exact_match, contains, regex, etc.)."
)


def _custom_python(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    return EvalScore(0.0, False, _CUSTOM_PYTHON_DISABLED_REASON)


DEFAULT_OLLAMA_URL = "http://localhost:11434"


def check_ollama_url(url: Any) -> str | None:
    """Return a problem description unless url is an http(s) URL on a loopback host."""
    try:
        parts = urlsplit(str(url))
        host = parts.hostname or ""
        _ = parts.port  # raises ValueError on malformed port
    except ValueError:
        return "ollama_url is not a valid URL"
    if parts.scheme not in ("http", "https") or parts.username or parts.password:
        return "ollama_url must be a plain http(s) URL without credentials"
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host.lower() == "localhost"
    if not loopback:
        return "ollama_url must point to a loopback host (localhost, 127.0.0.1 or ::1); llm_judge is local-only"
    return None


def _llm_judge(config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    """Optional Ollama-based LLM judge. Returns a neutral score if unavailable."""
    url_problem = check_ollama_url(config.get("ollama_url", DEFAULT_OLLAMA_URL))
    if url_problem:
        return EvalScore(0.0, False, url_problem)
    try:
        import httpx  # type: ignore[import-not-found]
    except ImportError:
        return EvalScore(0.5, False, "llm_judge unavailable: httpx not installed")
    ollama_url = str(config.get("ollama_url", DEFAULT_OLLAMA_URL)).rstrip("/")
    model = str(config.get("model", "llama3"))
    pass_threshold = float(config.get("pass_threshold", 0.7))
    prompt_template = str(config.get(
        "prompt",
        "You are evaluating an AI agent's response.\n\n"
        "Input: {input}\nExpected: {expected_output}\nActual: {actual_output}\n\n"
        "Rate the actual response quality on a scale of 0.0 to 1.0.\n"
        "Reply with ONLY a number like: 0.85",
    ))
    try:
        prompt = prompt_template.format(
            input=_to_str(ctx.get("input")),
            expected_output=_to_str(ctx.get("expected_output")),
            actual_output=_to_str(ctx.get("actual_output")),
        )
    except KeyError:
        prompt = prompt_template
    try:
        resp = httpx.post(
            f"{ollama_url}/api/generate",
            json={"model": model, "prompt": prompt, "stream": False},
            timeout=30.0,
        )
        resp.raise_for_status()
        text = resp.json().get("response", "0.5").strip()
        m = re.search(r"\d+\.?\d*", text)
        raw = float(m.group()) if m else 0.5
        score = max(0.0, min(1.0, raw))
        passed = score >= pass_threshold
        return EvalScore(score, passed, f"llm_judge: {score:.2f} (threshold {pass_threshold})",
                         {"model": model, "raw": text[:200]})
    except Exception as exc:
        return EvalScore(0.5, False, f"llm_judge error: {exc}")


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

_EVALUATORS: dict[str, Any] = {
    "exact_match": _exact_match,
    "contains": _contains,
    "regex": _regex,
    "json_schema": _json_schema,
    "required_fields": _required_fields,
    "numeric_threshold": _numeric_threshold,
    "latency_threshold": _latency_threshold,
    "tool_call_correctness": _tool_call_correctness,
    "custom_python": _custom_python,
    "llm_judge": _llm_judge,
}

EVALUATOR_TYPES: frozenset[str] = frozenset(_EVALUATORS)

# Keys that must be present in the evaluator configuration at creation time.
_REQUIRED_CONFIG_KEYS: dict[str, list[str]] = {
    "exact_match": [],
    "contains": ["substring"],
    "regex": ["pattern"],
    "json_schema": ["schema"],
    "required_fields": ["fields"],
    "numeric_threshold": [],
    "latency_threshold": [],
    "tool_call_correctness": [],
    "custom_python": ["code"],
    "llm_judge": [],
}


def validate_evaluator_config(evaluator_type: str, config: dict[str, Any]) -> str | None:
    """Return an error message if config is missing required keys, else None."""
    required = _REQUIRED_CONFIG_KEYS.get(evaluator_type, [])
    missing = [k for k in required if k not in config]
    if missing:
        return (
            f"evaluator_type {evaluator_type!r} requires config "
            f"key(s): {missing}"
        )
    if evaluator_type == "llm_judge" and "ollama_url" in config:
        return check_ollama_url(config["ollama_url"])
    return None


def run_evaluation(evaluator_type: str, config: dict[str, Any], ctx: dict[str, Any]) -> EvalScore:
    fn = _EVALUATORS.get(evaluator_type)
    if fn is None:
        return EvalScore(0.0, False, f"unknown evaluator type: {evaluator_type!r}")
    return fn(config, ctx)


# ---------------------------------------------------------------------------
# Context builder
# ---------------------------------------------------------------------------

def _build_context(
    session: Session,
    store: ArtifactStore,
    item: DatasetItem,
    trace: Trace | None,
) -> dict[str, Any]:
    span_names: list[str] = []
    span_types: list[str] = []
    spans_data: list[dict[str, Any]] = []
    actual_output: Any = None

    if trace is not None:
        spans = list(session.scalars(
            select(Span).where(Span.trace_id == trace.id).order_by(Span.started_at, Span.id)
        ))
        for sp in spans:
            span_names.append(sp.name)
            span_types.append(sp.span_type)
            out = read_artifact(session, store, sp.output_reference)
            spans_data.append({
                "id": sp.id,
                "name": sp.name,
                "span_type": sp.span_type,
                "status": sp.status,
                "duration_ms": sp.duration_ms,
                "output": out,
            })
        root_spans = [s for s in spans if s.parent_span_id is None]
        if root_spans:
            root = max(root_spans, key=lambda s: s.started_at)
            actual_output = read_artifact(session, store, root.output_reference)

    return {
        "input": item.input,
        "expected_output": item.expected_output,
        "actual_output": actual_output,
        "duration_ms": trace.duration_ms if trace else None,
        "span_names": span_names,
        "span_types": span_types,
        "spans": spans_data,
    }


# ---------------------------------------------------------------------------
# Experiment runner
# ---------------------------------------------------------------------------

def run_experiment(
    session: Session,
    store: ArtifactStore,
    experiment: Experiment,
) -> None:
    """Run all evaluators across all dataset items and optional traces.

    Results are stored as ``EvaluationResult`` rows and the experiment status
    is updated to ``completed`` or ``failed``.
    """
    cfg = experiment.configuration or {}
    evaluator_ids: list[str] = cfg.get("evaluator_ids", [])
    trace_ids: list[str] = cfg.get("trace_ids", [])

    items = list(session.scalars(
        select(DatasetItem)
        .where(DatasetItem.dataset_id == experiment.dataset_id)
        .order_by(DatasetItem.id)
    ))
    if not items:
        experiment.status = "completed"
        experiment.configuration = {**cfg, "_note": "dataset is empty"}
        return

    evaluators: list[Evaluation] = []
    for eid in evaluator_ids:
        ev = session.get(Evaluation, eid)
        if ev is not None:
            evaluators.append(ev)

    if not evaluators:
        experiment.status = "failed"
        experiment.configuration = {**cfg, "_error": "no valid evaluators found"}
        return

    pairs: list[tuple[DatasetItem, Trace | None]] = []
    for i, item in enumerate(items):
        trace: Trace | None = None
        if i < len(trace_ids):
            trace = session.get(Trace, trace_ids[i])
        pairs.append((item, trace))

    for item, trace in pairs:
        ctx = _build_context(session, store, item, trace)
        for ev in evaluators:
            try:
                score_obj = run_evaluation(ev.evaluator_type, ev.configuration or {}, ctx)
            except Exception as exc:
                score_obj = EvalScore(0.0, False, f"evaluator error: {exc}")
            result = EvaluationResult(
                experiment_id=experiment.id,
                trace_id=trace.id if trace else None,
                evaluation_id=ev.id,
                score=score_obj.score,
                details={
                    "passed": score_obj.passed,
                    "reason": score_obj.reason,
                    "dataset_item_id": item.id,
                    **score_obj.details,
                },
            )
            session.add(result)

    experiment.status = "completed"
