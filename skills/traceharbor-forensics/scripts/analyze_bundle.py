#!/usr/bin/env python3
"""Standalone offline analyzer and comparator for TraceHarbor bundles (v1).

Standard library only. Requires no TraceHarbor installation, database, or server.
Treats all bundle JSON strictly as untrusted data: never executes or unpickles.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeGuard

SUPPORTED_FORMAT = "tracenest.bundle"
SUPPORTED_VERSION = 1
MAX_BUNDLE_BYTES = 50 * 1024 * 1024
MAX_SPANS = 100_000
MAX_DIFF_LINES = 160

_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{8,64}$")
_VALID_STATUSES = frozenset({"running", "ok", "error", "cancelled"})
_LLM_TYPES = frozenset({"llm", "model", "chat", "completion"})
_TOOL_TYPES = frozenset({"tool", "tool_call"})
_RETRIEVER_TYPES = frozenset({"retriever", "retrieval"})
_STALE_RUNNING_AGE = timedelta(hours=1)
_REDACTED_MARKER = "[REDACTED]"


class BundleValidationError(ValueError):
    """Raised when a bundle file is unreadable, malformed, or unsupported."""


def parse_iso_utc(raw: str, field_name: str = "timestamp") -> datetime:
    """Parse an ISO-8601 timestamp string and normalize it to timezone-aware UTC."""
    if not isinstance(raw, str) or not raw.strip():
        raise BundleValidationError(f"Invalid {field_name}: expected non-empty ISO-8601 string")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise BundleValidationError(f"Invalid {field_name}: {raw!r} is not ISO-8601") from exc
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_non_neg_number(value: Any, field_name: str) -> float | None:
    if value is None:
        return None
    if not _is_number(value) or float(value) < 0:
        raise BundleValidationError(f"Invalid {field_name}: expected non-negative number or null")
    return float(value)


def _load_and_validate_bundle(path: Path) -> tuple[dict[str, Any], list[datetime]]:
    """Read, size-check, parse, and strictly validate a tracenest.bundle v1 JSON file."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise BundleValidationError(f"Cannot access bundle file {path}: {exc}") from exc
    if size > MAX_BUNDLE_BYTES:
        raise BundleValidationError(
            f"Bundle file exceeds maximum supported size ({MAX_BUNDLE_BYTES} bytes)"
        )
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        raise BundleValidationError(f"Cannot read bundle file {path}: {exc}") from exc
    if len(raw_bytes) > MAX_BUNDLE_BYTES:
        raise BundleValidationError(
            f"Bundle file exceeds maximum supported size ({MAX_BUNDLE_BYTES} bytes)"
        )
    try:
        doc = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BundleValidationError(f"Bundle is not valid UTF-8 JSON: {exc}") from exc
    return validate_bundle_dict(doc)


def validate_bundle_dict(doc: Any) -> tuple[dict[str, Any], list[datetime]]:
    """Validate an already-parsed bundle dict and return (normalized_doc, parsed_span_starts)."""
    if not isinstance(doc, dict):
        raise BundleValidationError("Bundle root must be a JSON object")
    fmt = doc.get("format")
    if fmt != SUPPORTED_FORMAT:
        raise BundleValidationError(
            f"Unsupported format {fmt!r}; expected {SUPPORTED_FORMAT!r}"
        )
    ver = doc.get("version")
    if type(ver) is not int or ver != SUPPORTED_VERSION:
        raise BundleValidationError(
            f"Unsupported bundle version {ver!r}; expected {SUPPORTED_VERSION}"
        )

    trace = doc.get("trace")
    if not isinstance(trace, dict):
        raise BundleValidationError("Missing or invalid 'trace' object")
    trace_id = trace.get("id")
    if not isinstance(trace_id, str) or not _ID_RE.match(trace_id):
        raise BundleValidationError(f"Invalid trace.id: {trace_id!r}")
    trace_name = trace.get("name")
    if not isinstance(trace_name, str) or not (1 <= len(trace_name) <= 256):
        raise BundleValidationError("Invalid trace.name: expected 1..256 character string")
    trace_status = trace.get("status", "ok")
    if trace_status not in _VALID_STATUSES:
        raise BundleValidationError(
            f"Invalid trace.status {trace_status!r}; expected one of {sorted(_VALID_STATUSES)}"
        )
    parse_iso_utc(trace.get("started_at", ""), "trace.started_at")
    if trace.get("ended_at") is not None:
        parse_iso_utc(trace["ended_at"], "trace.ended_at")
    _validate_non_neg_number(trace.get("duration_ms"), "trace.duration_ms")
    if trace.get("metadata") is not None and not isinstance(trace["metadata"], dict):
        raise BundleValidationError("Invalid trace.metadata: expected object or null")
    if trace.get("tags") is not None and not isinstance(trace["tags"], list):
        raise BundleValidationError("Invalid trace.tags: expected array or null")

    spans = doc.get("spans")
    if not isinstance(spans, list):
        raise BundleValidationError("Missing or invalid 'spans' array")
    if len(spans) > MAX_SPANS:
        raise BundleValidationError(f"Bundle contains {len(spans)} spans (limit {MAX_SPANS})")

    seen_ids: set[str] = set()
    parsed_starts: list[datetime] = []
    for idx, sp in enumerate(spans):
        if not isinstance(sp, dict):
            raise BundleValidationError(f"spans[{idx}] must be an object")
        sid = sp.get("id")
        if not isinstance(sid, str) or not _ID_RE.match(sid):
            raise BundleValidationError(f"Invalid spans[{idx}].id: {sid!r}")
        if sid in seen_ids:
            raise BundleValidationError(f"Duplicate span id in bundle: {sid}")
        seen_ids.add(sid)

        parent_id = sp.get("parent_span_id")
        if parent_id is not None and (not isinstance(parent_id, str) or not _ID_RE.match(parent_id)):
            raise BundleValidationError(f"Invalid spans[{idx}].parent_span_id: {parent_id!r}")
        name = sp.get("name")
        if not isinstance(name, str) or not (1 <= len(name) <= 256):
            raise BundleValidationError(
                f"Invalid spans[{idx}].name: expected 1..256 character string"
            )
        stype = sp.get("span_type", "custom")
        if not isinstance(stype, str) or len(stype) > 64:
            raise BundleValidationError(f"Invalid spans[{idx}].span_type: {stype!r}")
        status = sp.get("status", "ok")
        if status not in _VALID_STATUSES:
            raise BundleValidationError(f"Invalid spans[{idx}].status: {status!r}")
        parsed_starts.append(parse_iso_utc(sp.get("started_at", ""), f"spans[{idx}].started_at"))
        if sp.get("ended_at") is not None:
            parse_iso_utc(sp["ended_at"], f"spans[{idx}].ended_at")
        _validate_non_neg_number(sp.get("duration_ms"), f"spans[{idx}].duration_ms")
        attrs = sp.get("attributes")
        if attrs is not None and not isinstance(attrs, dict):
            raise BundleValidationError(f"Invalid spans[{idx}].attributes: expected object")
        err = sp.get("error")
        if err is not None and not isinstance(err, dict):
            raise BundleValidationError(f"Invalid spans[{idx}].error: expected object or null")
        events = sp.get("events")
        if events is not None and not isinstance(events, list):
            raise BundleValidationError(f"Invalid spans[{idx}].events: expected array or null")

    return doc, parsed_starts


def canonical_sha256(value: Any) -> str:
    """Hash JSON structurally with sorted keys (order-independent)."""
    raw = json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def legacy_sha256(value: Any) -> str:
    """Match TraceHarbor backend serialization (unsorted keys, compact UTF-8 JSON)."""
    raw = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _is_truncated_payload(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and value.get("_truncated") is True
        and "original_bytes" in value
        and "preview" in value
    )


def _contains_redacted(value: Any, _depth: int = 0) -> bool:
    if _depth > 20:
        return False
    if isinstance(value, str):
        return _REDACTED_MARKER in value
    if isinstance(value, dict):
        return any(_contains_redacted(v, _depth + 1) for v in value.values())
    if isinstance(value, list):
        return any(_contains_redacted(v, _depth + 1) for v in value)
    return False


def _category(sp: dict[str, Any]) -> str:
    attrs = sp.get("attributes") or {}
    st = str(sp.get("span_type") or "custom").lower()
    if st in _LLM_TYPES or "llm.model" in attrs:
        return "llm"
    if st in _TOOL_TYPES or "tool.name" in attrs:
        return "tool"
    if st in _RETRIEVER_TYPES:
        return "retriever"
    return "other"


def _sorted_spans(spans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        spans,
        key=lambda sp: (parse_iso_utc(sp["started_at"], "span.started_at"), str(sp["id"])),
    )


def _error_fields(sp: dict[str, Any]) -> tuple[str | None, str | None]:
    err = sp.get("error")
    if not isinstance(err, dict):
        return None, None
    etype = err.get("type")
    emsg = err.get("message")
    etype_out = str(etype)[:256] or None if etype is not None else None
    emsg_out = str(emsg)[:2000] if emsg is not None else None
    return etype_out, emsg_out


def _recompute_aggregates(spans: list[dict[str, Any]]) -> dict[str, Any]:
    error_count = sum(1 for sp in spans if sp.get("status") == "error")
    tokens_seen = False
    total_tokens = 0.0
    cost_seen = False
    total_cost = 0.0
    for sp in spans:
        attrs = sp.get("attributes") or {}
        tok = attrs.get("llm.usage.total_tokens")
        if _is_number(tok):
            tokens_seen = True
            total_tokens += float(tok)
        cost = attrs.get("cost.estimated_usd")
        if _is_number(cost):
            cost_seen = True
            total_cost += float(cost)
    return {
        "span_count": len(spans),
        "error_count": error_count,
        "total_tokens": int(total_tokens) if tokens_seen else None,
        "cost_usd": round(total_cost, 8) if cost_seen else None,
    }


def analyze_bundle(
    doc: dict[str, Any],
    *,
    checksum_mode: str = "canonical",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run diagnostics on a validated tracenest.bundle v1 dictionary."""
    if checksum_mode not in ("canonical", "legacy"):
        raise ValueError(f"Invalid checksum_mode: {checksum_mode!r}")
    validate_bundle_dict(doc)
    ref_now = (now or datetime.now(UTC)).astimezone(UTC)
    hasher = canonical_sha256 if checksum_mode == "canonical" else legacy_sha256

    trace = doc["trace"]
    spans = _sorted_spans(list(doc["spans"]))
    sanitized = doc.get("sanitized") is True
    span_ids = {str(s["id"]) for s in spans}
    children_map: dict[str | None, list[dict[str, Any]]] = defaultdict(list)
    for sp in spans:
        parent = sp.get("parent_span_id")
        key = str(parent) if parent in span_ids else None
        children_map[key].append(sp)

    # Time breakdown (matching core/diagnostics.py:analyze_trace).
    llm_ms = 0.0
    tool_ms = 0.0
    retriever_ms = 0.0
    other_leaf_ms = 0.0
    for sp in spans:
        dur = float(sp.get("duration_ms") or 0.0)
        cat = _category(sp)
        if cat == "llm":
            llm_ms += dur
        elif cat == "tool":
            tool_ms += dur
        elif cat == "retriever":
            retriever_ms += dur
        elif not children_map.get(str(sp["id"])):
            other_leaf_ms += dur

    raw_trace_dur = trace.get("duration_ms")
    trace_dur = float(raw_trace_dur or 0.0)
    active_ms = llm_ms + tool_ms + retriever_ms + other_leaf_ms
    orchestration_ms = max(0.0, trace_dur - active_ms) if trace_dur > 0 else 0.0
    denom = max(trace_dur, active_ms, 1.0) if (trace_dur > 0 or active_ms > 0) else 0.0
    overlapping_detected = trace_dur > 0 and active_ms > trace_dur

    def _pct(val: float) -> float:
        return round((val / denom) * 100.0, 1) if denom > 0 else 0.0

    time_breakdown = {
        "trace_duration_ms": round(trace_dur, 3) if raw_trace_dur is not None else None,
        "llm_ms": round(llm_ms, 3),
        "tool_ms": round(tool_ms, 3),
        "retriever_ms": round(retriever_ms, 3),
        "other_ms": round(other_leaf_ms, 3),
        "orchestration_ms": round(orchestration_ms, 3),
        "llm_pct": _pct(llm_ms),
        "tool_pct": _pct(tool_ms),
        "retriever_pct": _pct(retriever_ms),
        "other_pct": _pct(other_leaf_ms),
        "orchestration_pct": _pct(orchestration_ms),
    }

    # Slowest leaf span (or all spans if none are leaves).
    candidates = [s for s in spans if not children_map.get(str(s["id"]))] or spans
    with_dur = [s for s in candidates if s.get("duration_ms") is not None]
    slowest_span = None
    if with_dur:
        top = max(with_dur, key=lambda s: float(s.get("duration_ms") or 0.0))
        top_dur = float(top["duration_ms"])
        slowest_span = {
            "span_id": top["id"],
            "name": top["name"],
            "span_type": top.get("span_type", "custom"),
            "duration_ms": top_dur,
            "share_pct": round((top_dur / denom) * 100.0, 1) if denom > 0 else None,
        }

    # Top token-consuming span.
    token_spans: list[tuple[dict[str, Any], float]] = []
    for s in spans:
        tok_val = (s.get("attributes") or {}).get("llm.usage.total_tokens")
        if _is_number(tok_val):
            token_spans.append((s, float(tok_val)))
    top_token_span = None
    if token_spans:
        total_tok = sum(t for _, t in token_spans)
        top_t_sp, top_t_val = max(token_spans, key=lambda pair: pair[1])
        top_token_span = {
            "span_id": top_t_sp["id"],
            "name": top_t_sp["name"],
            "span_type": top_t_sp.get("span_type", "custom"),
            "total_tokens": int(top_t_val),
            "share_pct": round((top_t_val / total_tok) * 100.0, 1) if total_tok > 0 else None,
        }

    # Failure origin heuristic (earliest error span with no failed child).
    error_spans = [s for s in spans if s.get("status") == "error"]
    failed_parents = {
        str(s["parent_span_id"])
        for s in error_spans
        if s.get("parent_span_id") in span_ids
    }
    origin_candidates = [s for s in error_spans if str(s["id"]) not in failed_parents] or error_spans
    failure_origin = None
    if origin_candidates:
        orig = origin_candidates[0]
        err_type, err_msg = _error_fields(orig)
        failure_origin = {
            "span_id": orig["id"],
            "name": orig["name"],
            "span_type": orig.get("span_type", "custom"),
            "error_type": err_type,
            "error_message": err_msg,
        }

    # Input checksums (excluding null and truncated payloads).
    null_input_count = 0
    truncated_span_ids: list[str] = []
    input_hashes: dict[str, str] = {}
    redacted_input_ids: set[str] = set()
    for sp in spans:
        inp = sp.get("input")
        sid = str(sp["id"])
        if inp is None:
            null_input_count += 1
        elif _is_truncated_payload(inp):
            truncated_span_ids.append(sid)
        else:
            input_hashes[sid] = hasher(inp)
            if sanitized and _contains_redacted(inp):
                redacted_input_ids.add(sid)

    # Loop / repetition detection (matching core/diagnostics.py thresholds).
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for sp in spans:
        grouped[(str(sp.get("span_type", "custom")), str(sp["name"]))].append(sp)

    loops: list[dict[str, Any]] = []
    alerts: list[dict[str, Any]] = []
    sanitized_loop_warning = False
    for (stype, name), grp in grouped.items():
        if len(grp) < 3:
            continue
        chks = [input_hashes[str(s["id"])] for s in grp if str(s["id"]) in input_hashes]
        counts = Counter(chks)
        max_identical = max(counts.values()) if counts else 0
        is_operational = stype.lower() in (_TOOL_TYPES | _LLM_TYPES | _RETRIEVER_TYPES)
        if max_identical >= 2 or (is_operational and len(grp) >= 4) or len(grp) >= 5:
            kind = "identical_input_loop" if max_identical >= 2 else "repeated_calls"
            matched_redacted = False
            if kind == "identical_input_loop" and sanitized:
                dup_hashes = {h for h, c in counts.items() if c >= 2}
                matched_redacted = any(
                    input_hashes.get(str(s["id"])) in dup_hashes
                    and str(s["id"]) in redacted_input_ids
                    for s in grp
                )
                if matched_redacted:
                    sanitized_loop_warning = True
            loop_entry: dict[str, Any] = {
                "name": name,
                "span_type": stype,
                "count": len(grp),
                "identical_input_count": max_identical,
                "kind": kind,
                "span_ids": [s["id"] for s in grp[:20]],
            }
            if matched_redacted:
                loop_entry["redacted_input_involved"] = True
            loops.append(loop_entry)
            detail = (
                f"{max_identical} with identical input"
                if max_identical >= 2
                else f"called {len(grp)} times"
            )
            alerts.append({
                "severity": "warn",
                "code": kind,
                "message": f"Possible loop: {name} ({stype}) ran {len(grp)}x ({detail}).",
                "span_id": grp[0]["id"],
            })

    if sanitized_loop_warning:
        alerts.append({
            "severity": "warn",
            "code": "sanitized_loop_uncertainty",
            "message": (
                "Bundle is sanitized; matched repeated inputs contain '[REDACTED]'. "
                "Distinct original values may have become indistinguishable after redaction."
            ),
            "span_id": None,
        })

    if truncated_span_ids:
        alerts.append({
            "severity": "warn",
            "code": "truncated_inputs",
            "message": (
                f"{len(truncated_span_ids)} span(s) have truncated input payloads and were "
                "excluded from identical-input loop detection."
            ),
            "span_id": truncated_span_ids[0],
        })

    orphan_ids = [
        str(s["id"])
        for s in spans
        if s.get("parent_span_id") and str(s["parent_span_id"]) not in span_ids
    ]
    if orphan_ids:
        alerts.append({
            "severity": "warn",
            "code": "orphan_spans",
            "message": f"{len(orphan_ids)} span(s) reference a missing parent span.",
            "span_id": orphan_ids[0],
        })

    started = parse_iso_utc(trace["started_at"], "trace.started_at")
    if trace.get("status") == "running" and (ref_now - started) > _STALE_RUNNING_AGE:
        alerts.append({
            "severity": "warn",
            "code": "stale_running",
            "message": "Trace has been in 'running' status for over 1 hour (missing trace.end?).",
            "span_id": None,
        })

    if failure_origin:
        err_label = failure_origin["error_type"] or "Error"
        alerts.insert(0, {
            "severity": "error",
            "code": "failure_origin",
            "message": f"Failure originated in {failure_origin['name']} ({err_label}).",
            "span_id": failure_origin["span_id"],
        })

    retry_events = sum(
        1
        for sp in spans
        for ev in (sp.get("events") or [])
        if isinstance(ev, dict) and str(ev.get("type", "")).lower() == "retry"
    )
    aggs = _recompute_aggregates(spans)

    observed: list[str] = [
        f"Trace '{trace['name']}' status={trace.get('status', 'ok')} with "
        f"{aggs['span_count']} span(s) and {aggs['error_count']} error span(s).",
    ]
    if aggs["total_tokens"] is not None:
        observed.append(f"Reported total tokens across spans: {aggs['total_tokens']}.")
    if aggs["cost_usd"] is not None:
        observed.append(f"Reported estimated cost across priced spans: ${aggs['cost_usd']:.6f}.")
    if retry_events:
        observed.append(f"Observed {retry_events} span event(s) with type='retry'.")
    if orphan_ids:
        observed.append(f"Observed {len(orphan_ids)} orphan span(s) referencing unseen parents.")
    if truncated_span_ids:
        observed.append(f"Observed {len(truncated_span_ids)} truncated input payload(s).")

    likely: list[str] = []
    if failure_origin:
        likely.append(
            f"Failure-origin heuristic points to '{failure_origin['name']}' "
            f"(span {failure_origin['span_id']}, earliest error span with no failed child). "
            "Verify whether an upstream input or external dependency caused this error."
        )
    for lp in loops:
        likely.append(
            f"Repetition pattern on '{lp['name']}' ({lp['kind']}, {lp['count']}x) may indicate "
            "a retry/agent loop or legitimate repeated calls."
        )

    unknown: list[str] = [
        "Bundle v1 omits trace-level environment and Artifact.checksum; "
        f"input hashes were recomputed client-side using '{checksum_mode}' JSON mode.",
        "Bundle v1 serializes both absent input references and JSON null as 'input': null; "
        f"{null_input_count} span(s) with null input were excluded from identical-input hashing.",
        "Heuristics cannot prove root cause or runtime code paths outside recorded spans.",
    ]
    if aggs["total_tokens"] is None:
        unknown.append("No llm.usage.total_tokens attributes were recorded.")
    if aggs["cost_usd"] is None:
        unknown.append("No cost.estimated_usd attributes were recorded (requires user pricing).")
    if sanitized:
        unknown.append(
            "Bundle is sanitized (redacted); sensitive values cannot be inspected or "
            "distinguished reliably."
        )
    if overlapping_detected:
        unknown.append(
            "Sum of categorized active span durations exceeds trace duration "
            "(likely concurrent/overlapping spans); orchestration_ms was clamped to 0."
        )

    return {
        "bundle_meta": {
            "format": doc.get("format"),
            "version": doc.get("version"),
            "exported_by": doc.get("exported_by"),
            "sanitized": sanitized,
            "project": doc.get("project"),
            "trace_name": trace.get("name"),
            "trace_status": trace.get("status", "ok"),
            "started_at": trace.get("started_at"),
            "ended_at": trace.get("ended_at"),
            "tags": list(trace.get("tags") or []),
            "checksum_mode": checksum_mode,
            "evaluated_at": ref_now.isoformat(),
        },
        "summary": {
            **aggs,
            "null_input_count": null_input_count,
            "truncated_input_count": len(truncated_span_ids),
            "retry_event_count": retry_events,
            "overlapping_children_detected": overlapping_detected,
        },
        # Top-level diagnostic fields mirroring src/tracenest/core/diagnostics.py.
        "trace_id": trace["id"],
        "span_count": aggs["span_count"],
        "time_breakdown": time_breakdown,
        "slowest_span": slowest_span,
        "top_token_span": top_token_span,
        "failure_origin": failure_origin,
        "loops": loops,
        "orphan_count": len(orphan_ids),
        "orphan_span_ids": orphan_ids,
        "alerts": alerts,
        "error_spans": [
            {
                "span_id": s["id"],
                "parent_span_id": s.get("parent_span_id"),
                "name": s["name"],
                "span_type": s.get("span_type", "custom"),
                "error_type": _error_fields(s)[0],
                "error_message": _error_fields(s)[1],
                "is_origin_candidate": bool(
                    failure_origin and s["id"] == failure_origin["span_id"]
                ),
            }
            for s in error_spans
        ],
        "evidence": {
            "observed": observed,
            "likely_explanations": likely,
            "unknown_or_unverified": unknown,
        },
    }


def _pretty_lines(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    return text.splitlines()


def unified_json_diff(
    a: Any,
    b: Any,
    label_a: str = "before",
    label_b: str = "after",
    max_lines: int = MAX_DIFF_LINES,
) -> list[str]:
    """Return bounded unified diff lines between two JSON-serializable values."""
    if a == b:
        return []
    lines = list(
        difflib.unified_diff(
            _pretty_lines(a),
            _pretty_lines(b),
            fromfile=label_a,
            tofile=label_b,
            lineterm="",
        )
    )
    if len(lines) > max_lines:
        omitted = len(lines) - max_lines
        lines = [*lines[:max_lines], f"... ({omitted} more diff line(s) omitted)"]
    return lines


def _align_spans(
    spans_a: list[dict[str, Any]],
    spans_b: list[dict[str, Any]],
) -> tuple[list[tuple[dict[str, Any] | None, dict[str, Any] | None]], str]:
    """Align spans matching core/compare.py::_align_spans()."""
    by_id_a = {str(s["id"]): s for s in spans_a}
    by_id_b = {str(s["id"]): s for s in spans_b}
    prov_map: dict[str, dict[str, Any]] = {}
    strategy = "fifo_type_name"

    for sb in spans_b:
        src_id = (sb.get("attributes") or {}).get("replay.source_span_id")
        if isinstance(src_id, str) and src_id in by_id_a and src_id not in prov_map:
            prov_map[src_id] = sb
            strategy = "provenance_b_to_a"
    if not prov_map:
        for sa in spans_a:
            src_id = (sa.get("attributes") or {}).get("replay.source_span_id")
            if isinstance(src_id, str) and src_id in by_id_b and str(sa["id"]) not in prov_map:
                prov_map[str(sa["id"])] = by_id_b[src_id]
                strategy = "provenance_a_to_b"

    if prov_map:
        pairs: list[tuple[dict[str, Any] | None, dict[str, Any] | None]] = []
        used_b: set[str] = set()
        for sa in spans_a:
            sb_match = prov_map.get(str(sa["id"]))
            if sb_match is not None:
                used_b.add(str(sb_match["id"]))
            pairs.append((sa, sb_match))
        for sb in spans_b:
            if str(sb["id"]) not in used_b:
                pairs.append((None, sb))
        return pairs, strategy

    buckets_b: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for sb in spans_b:
        buckets_b[(str(sb.get("span_type", "custom")), str(sb["name"]))].append(sb)

    pairs = []
    used_b = set()
    for sa in spans_a:
        q = buckets_b.get((str(sa.get("span_type", "custom")), str(sa["name"])))
        if q:
            sb_match = q.pop(0)
            used_b.add(str(sb_match["id"]))
            pairs.append((sa, sb_match))
        else:
            pairs.append((sa, None))
    for sb in spans_b:
        if str(sb["id"]) not in used_b:
            pairs.append((None, sb))
    return pairs, strategy


def _span_brief(sp: dict[str, Any] | None) -> dict[str, Any] | None:
    if sp is None:
        return None
    attrs = sp.get("attributes") or {}
    err_type, err_msg = _error_fields(sp)
    return {
        "id": sp["id"],
        "name": sp["name"],
        "span_type": sp.get("span_type", "custom"),
        "status": sp.get("status", "ok"),
        "duration_ms": sp.get("duration_ms"),
        "error_type": err_type,
        "error_message": err_msg,
        "model": attrs.get("llm.model"),
        "total_tokens": attrs.get("llm.usage.total_tokens"),
    }


def _num_delta(a: float | int | None, b: float | int | None) -> float | int | None:
    if a is None and b is None:
        return None
    return (b or 0) - (a or 0)


def compare_bundles(doc_a: dict[str, Any], doc_b: dict[str, Any]) -> dict[str, Any]:
    """Compare two validated tracenest.bundle v1 dictionaries span by span."""
    validate_bundle_dict(doc_a)
    validate_bundle_dict(doc_b)
    trace_a, trace_b = doc_a["trace"], doc_b["trace"]
    spans_a = _sorted_spans(list(doc_a["spans"]))
    spans_b = _sorted_spans(list(doc_b["spans"]))
    agg_a = _recompute_aggregates(spans_a)
    agg_b = _recompute_aggregates(spans_b)
    aligned, strategy = _align_spans(spans_a, spans_b)

    rows: list[dict[str, Any]] = []
    matched = changed = only_a = only_b = 0

    for sa, sb in aligned:
        in_a = sa.get("input") if sa else None
        out_a = sa.get("output") if sa else None
        in_b = sb.get("input") if sb else None
        out_b = sb.get("output") if sb else None

        if sa and sb:
            match_type = "matched"
            matched += 1
        elif sa:
            match_type = "only_a"
            only_a += 1
        else:
            match_type = "only_b"
            only_b += 1

        status_changed = bool(sa and sb and sa.get("status", "ok") != sb.get("status", "ok"))
        error_changed = bool(sa and sb and _error_fields(sa) != _error_fields(sb))
        input_changed = bool(sa and sb and in_a != in_b)
        output_changed = bool(sa and sb and out_a != out_b)
        if sa and sb and (status_changed or error_changed or input_changed or output_changed):
            changed += 1

        dur_delta: float | None = None
        if (
            sa
            and sb
            and sa.get("duration_ms") is not None
            and sb.get("duration_ms") is not None
        ):
            dur_delta = round(float(sb["duration_ms"]) - float(sa["duration_ms"]), 3)

        ref = sa if sa is not None else sb
        assert ref is not None
        rows.append({
            "match_type": match_type,
            "name": ref["name"],
            "span_type": ref.get("span_type", "custom"),
            "span_a": _span_brief(sa),
            "span_b": _span_brief(sb),
            "status_changed": status_changed,
            "error_changed": error_changed,
            "input_changed": input_changed,
            "output_changed": output_changed,
            "duration_delta_ms": dur_delta,
            "input_diff": (
                unified_json_diff(in_a, in_b, "trace_a.input", "trace_b.input")
                if (sa and sb and input_changed)
                else []
            ),
            "output_diff": (
                unified_json_diff(out_a, out_b, "trace_a.output", "trace_b.output")
                if (sa and sb and output_changed)
                else []
            ),
        })

    dur_a, dur_b = trace_a.get("duration_ms"), trace_b.get("duration_ms")
    dur_diff = (
        round(float(dur_b or 0.0) - float(dur_a or 0.0), 3)
        if dur_a is not None or dur_b is not None
        else None
    )
    cost_a, cost_b = agg_a["cost_usd"], agg_b["cost_usd"]
    cost_diff = (
        round(float(cost_b or 0.0) - float(cost_a or 0.0), 8)
        if cost_a is not None or cost_b is not None
        else None
    )

    limitations = [
        "Bundle v1 omits trace-level environment and DB aggregate columns; "
        "span_count, error_count, total_tokens, and cost_usd were recomputed from spans.",
    ]
    if doc_a.get("sanitized") or doc_b.get("sanitized"):
        limitations.append(
            "At least one bundle is sanitized; redacted values may mask real payload differences."
        )

    return {
        "alignment_strategy": strategy,
        "trace_a": {
            "id": trace_a["id"],
            "name": trace_a["name"],
            "project": doc_a.get("project"),
            "status": trace_a.get("status", "ok"),
            "duration_ms": dur_a,
            "sanitized": doc_a.get("sanitized") is True,
            **agg_a,
        },
        "trace_b": {
            "id": trace_b["id"],
            "name": trace_b["name"],
            "project": doc_b.get("project"),
            "status": trace_b.get("status", "ok"),
            "duration_ms": dur_b,
            "sanitized": doc_b.get("sanitized") is True,
            **agg_b,
        },
        "summary": {
            "duration_delta_ms": dur_diff,
            "span_count_delta": agg_b["span_count"] - agg_a["span_count"],
            "error_count_delta": agg_b["error_count"] - agg_a["error_count"],
            "token_delta": _num_delta(agg_a["total_tokens"], agg_b["total_tokens"]),
            "cost_delta_usd": cost_diff,
            "matched_spans": matched,
            "changed_spans": changed,
            "only_a_spans": only_a,
            "only_b_spans": only_b,
        },
        "spans": rows,
        "limitations": limitations,
    }


def _md_escape(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ").strip()


def format_analysis_markdown(report: dict[str, Any]) -> str:
    """Render an analyze_bundle() report as Markdown."""
    meta = report["bundle_meta"]
    sm = report["summary"]
    tb = report["time_breakdown"]
    lines = [
        f"# TraceHarbor Forensics Report: {_md_escape(meta['trace_name'])}",
        "",
        "## Executive Summary",
        "",
        f"- **Trace:** `{report['trace_id']}` (`{meta['trace_status']}`)",
        f"- **Spans / Errors:** `{sm['span_count']}` spans · `{sm['error_count']}` errors",
    ]
    if report["failure_origin"]:
        fo = report["failure_origin"]
        lines.append(
            f"- **Likely Failure Origin (heuristic):** `{_md_escape(fo['name'])}` "
            f"(`{_md_escape(fo['error_type'] or 'Error')}`) — span `{fo['span_id']}`"
        )
    if report["slowest_span"]:
        ss = report["slowest_span"]
        lines.append(
            f"- **Slowest Span:** `{_md_escape(ss['name'])}` ({ss['span_type']}) — "
            f"`{ss['duration_ms']} ms` ({ss['share_pct']}%)"
        )

    lines.extend([
        "",
        "## Bundle Metadata",
        "",
        f"- **Format / Version:** `{meta['format']}` v`{meta['version']}`",
        f"- **Project:** `{meta['project']}`",
        f"- **Sanitized:** `{meta['sanitized']}`",
        f"- **Exported By:** `{meta['exported_by']}`",
        f"- **Checksum Mode:** `{meta['checksum_mode']}`",
        f"- **Evaluated At (UTC):** `{meta['evaluated_at']}`",
        "",
        "## Trace Statistics",
        "",
        f"- **Trace Duration:** `{tb['trace_duration_ms']} ms`",
        (
            f"- **Time Breakdown:** LLM `{tb['llm_ms']} ms` ({tb['llm_pct']}%) · "
            f"Tools `{tb['tool_ms']} ms` ({tb['tool_pct']}%) · "
            f"Retriever `{tb['retriever_ms']} ms` ({tb['retriever_pct']}%) · "
            f"Other `{tb['other_ms']} ms` ({tb['other_pct']}%) · "
            f"Orchestration `{tb['orchestration_ms']} ms` ({tb['orchestration_pct']}%)"
        ),
        f"- **Total Tokens:** `{sm['total_tokens'] if sm['total_tokens'] is not None else 'none reported'}`",
        f"- **Estimated Cost (USD):** `{sm['cost_usd'] if sm['cost_usd'] is not None else 'none reported'}`",
        f"- **Orphan Spans:** `{report['orphan_count']}`",
        f"- **Null Inputs:** `{sm['null_input_count']}` · **Truncated Inputs:** `{sm['truncated_input_count']}`",
        "",
        "## Findings & Alerts",
        "",
    ])
    if report["alerts"]:
        for alert in report["alerts"]:
            sev = alert["severity"].upper()
            span_note = f" (span `{alert['span_id']}`)" if alert["span_id"] else ""
            lines.append(f"- **[{sev}] `{alert['code']}`:** {_md_escape(alert['message'])}{span_note}")
    else:
        lines.append("- No diagnostic alerts triggered.")

    lines.extend(["", "## Evidence Classification", "", "### Observed Evidence", ""])
    for item in report["evidence"]["observed"]:
        lines.append(f"- {item}")

    lines.extend(["", "### Likely Explanations (Heuristics — Not Confirmed Root Cause)", ""])
    if report["evidence"]["likely_explanations"]:
        for item in report["evidence"]["likely_explanations"]:
            lines.append(f"- {item}")
    else:
        lines.append("- None flagged.")

    lines.extend(["", "### Unknown or Unverified / Limitations", ""])
    for item in report["evidence"]["unknown_or_unverified"]:
        lines.append(f"- {item}")

    lines.extend(["", "## Recommended Next Steps", ""])
    if report["failure_origin"]:
        fo = report["failure_origin"]
        lines.append(
            f"- Inspect span `{fo['span_id']}` (`{_md_escape(fo['name'])}`) input/output/error "
            "stacktrace and verify external dependencies."
        )
    if report["loops"]:
        lines.append(
            "- Review repeated-call spans and confirm whether retries or stop conditions "
            "behaved as intended."
        )
    if report["orphan_count"]:
        lines.append(
            "- Check `contextvars.copy_context()` or explicit `parent=span.context` propagation "
            "around threads/executors."
        )
    if sm["total_tokens"] is None:
        lines.append("- Call `span.set_usage(...)` on LLM spans to capture token telemetry.")
    if not (report["failure_origin"] or report["loops"] or report["orphan_count"]):
        lines.append("- No immediate failures, loops, or orphans detected in the recorded spans.")

    return "\n".join(lines).rstrip() + "\n"


def format_compare_markdown(report: dict[str, Any]) -> str:
    """Render a compare_bundles() report as Markdown."""
    ta, tb, sm = report["trace_a"], report["trace_b"], report["summary"]
    lines = [
        "# TraceHarbor Bundle Comparison",
        "",
        "## Executive Summary",
        "",
        f"- **Baseline (A):** `{ta['name']}` (`{ta['id']}`, `{ta['status']}`)",
        f"- **Candidate (B):** `{tb['name']}` (`{tb['id']}`, `{tb['status']}`)",
        f"- **Alignment Strategy:** `{report['alignment_strategy']}`",
        f"- **Duration Delta:** `{sm['duration_delta_ms']} ms`",
        (
            f"- **Span / Error Delta:** `{sm['span_count_delta']:+d}` spans · "
            f"`{sm['error_count_delta']:+d}` errors"
        ),
        f"- **Token Delta:** `{sm['token_delta']}` · **Cost Delta (USD):** `{sm['cost_delta_usd']}`",
        (
            f"- **Spans:** `{sm['matched_spans']}` matched · `{sm['changed_spans']}` changed · "
            f"`{sm['only_a_spans']}` only in A · `{sm['only_b_spans']}` only in B"
        ),
        "",
        "## Span Differences",
        "",
        "| Span | Type | Match | Status Changed | Input Changed | Output Changed | Duration Delta (ms) |",
        "|---|---|---|---|---|---|---:|",
    ]
    for row in report["spans"]:
        dur = row["duration_delta_ms"] if row["duration_delta_ms"] is not None else "-"
        lines.append(
            f"| `{_md_escape(row['name'])}` | `{_md_escape(row['span_type'])}` | "
            f"`{row['match_type']}` | `{row['status_changed']}` | `{row['input_changed']}` | "
            f"`{row['output_changed']}` | {dur} |"
        )

    diff_rows = [r for r in report["spans"] if r["input_diff"] or r["output_diff"]]
    if diff_rows:
        lines.extend(["", "## Payload Diffs", ""])
        for row in diff_rows[:20]:
            lines.append(f"### `{_md_escape(row['name'])}` (`{row['span_type']}`)")
            if row["input_diff"]:
                lines.extend(["", "**Input Diff:**", "```diff", *row["input_diff"], "```"])
            if row["output_diff"]:
                lines.extend(["", "**Output Diff:**", "```diff", *row["output_diff"], "```"])
            lines.append("")

    lines.extend(["## Limitations", ""])
    for lim in report["limitations"]:
        lines.append(f"- {lim}")
    return "\n".join(lines).rstrip() + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Offline analyzer and comparator for TraceHarbor tracenest.bundle v1 JSON files. "
            "Standard library only."
        )
    )
    parser.add_argument("bundle", nargs="?", type=Path, help="Path to a bundle JSON file.")
    parser.add_argument(
        "--compare",
        nargs=2,
        metavar=("BASELINE", "CANDIDATE"),
        type=Path,
        help="Compare two bundle JSON files side by side.",
    )
    parser.add_argument(
        "--format",
        dest="fmt",
        choices=("json", "markdown"),
        default="json",
        help="Output format (default: json).",
    )
    parser.add_argument(
        "--checksum-mode",
        choices=("canonical", "legacy"),
        default="canonical",
        help=(
            "Input hashing mode for repeated-input loop detection. "
            "'canonical' (default) sorts dict keys so structurally identical objects match "
            "regardless of key order. 'legacy' matches the current TraceHarbor backend "
            "(unsorted keys)."
        ),
    )
    parser.add_argument(
        "--now",
        help="Optional ISO-8601 UTC reference time for deterministic stale_running checks.",
    )
    parser.add_argument("--output", "-o", type=Path, help="Optional output file path.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if bool(args.bundle) == bool(args.compare):
        parser.error("Provide either a single bundle path OR --compare BASELINE CANDIDATE.")

    try:
        if args.compare:
            doc_a, _ = _load_and_validate_bundle(args.compare[0])
            doc_b, _ = _load_and_validate_bundle(args.compare[1])
            report = compare_bundles(doc_a, doc_b)
            rendered = (
                format_compare_markdown(report)
                if args.fmt == "markdown"
                else json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n"
            )
        else:
            ref_now = parse_iso_utc(args.now, "--now") if args.now else None
            doc, _ = _load_and_validate_bundle(args.bundle)
            report = analyze_bundle(doc, checksum_mode=args.checksum_mode, now=ref_now)
            rendered = (
                format_analysis_markdown(report)
                if args.fmt == "markdown"
                else json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n"
            )
    except BundleValidationError as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 2
    except OSError as exc:
        sys.stderr.write(f"I/O Error: {exc}\n")
        return 1

    if args.output:
        try:
            args.output.write_text(rendered, encoding="utf-8")
        except OSError as exc:
            sys.stderr.write(f"Cannot write output file {args.output}: {exc}\n")
            return 1
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
