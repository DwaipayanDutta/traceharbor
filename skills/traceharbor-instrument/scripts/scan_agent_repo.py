#!/usr/bin/env python3
"""Read-only AST scanner for TraceHarbor instrumentation planning.

Standard library only. Uses filesystem reads and ``ast.parse()`` exclusively:
never imports or executes target code, never reads environment variables, and
never emits raw source lines, string literals, or default values.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import sys
from pathlib import Path
from typing import Any

SCHEMA_NAME = "tracenest.scan"
SCHEMA_VERSION = "1"
DEFAULT_MAX_FILE_BYTES = 1024 * 1024  # 1 MB
DEFAULT_MAX_FILES = 500

EXCLUDED_DIRS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
})

_FRAMEWORK_ROOTS: dict[str, str] = {
    "openai": "openai",
    "anthropic": "anthropic",
    "litellm": "litellm",
    "langchain": "langchain",
    "langchain_core": "langchain",
    "langchain_openai": "langchain",
    "langchain_anthropic": "langchain",
    "langchain_community": "langchain",
    "langgraph": "langgraph",
    "crewai": "crewai",
    "agents": "openai_agents_possible",
    "openai_agents": "openai_agents",
    "google.genai": "google_genai",
    "google.generativeai": "google_genai",
    "boto3": "boto3",
}

_TRACENEST_APIS = frozenset({"init", "trace", "start_span", "flush", "shutdown", "observe"})

_LLM_CALL_SUFFIXES = (
    "chat.completions.create",
    "responses.create",
    "messages.create",
)
_AMBIGUOUS_CALL_SUFFIXES = (
    "invoke",
    "ainvoke",
    "stream",
    "astream",
    "kickoff",
    "kickoff_async",
)
_RUNNER_CALL_SUFFIXES = (
    "Runner.run",
    "Runner.run_sync",
    "Runner.run_streamed",
)
_GRAPH_CALL_SUFFIXES = (
    "add_node",
    "add_conditional_edges",
)
_TOOL_DECORATORS = frozenset({"tool", "function_tool"})

_THREAD_PROC_SUFFIXES = (
    "threading.Thread",
    "Thread",
    "ThreadPoolExecutor",
    "ProcessPoolExecutor",
    "run_in_executor",
    "multiprocessing.Process",
    "multiprocessing.Pool",
    "Process",
    "Pool",
)
_ASYNC_CONCURRENCY_SUFFIXES = (
    "asyncio.gather",
    "asyncio.create_task",
    "asyncio.to_thread",
)

_SENSITIVE_HINTS = (
    "password",
    "passwd",
    "api_key",
    "apikey",
    "secret",
    "private_key",
    "access_key",
    "credentials",
    "credit_card",
    "ssn",
    "auth",
    "token",
)
_TOKEN_COUNT_ALLOWLIST = (
    "total_tokens",
    "prompt_tokens",
    "completion_tokens",
    "input_tokens",
    "output_tokens",
    "max_tokens",
    "token_count",
    "token_limit",
    "token_budget",
)


def _is_excluded_dir(name: str) -> bool:
    return name in EXCLUDED_DIRS or name.startswith("dist-")


def _dotted_name(node: ast.AST) -> str | None:
    parts: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _matches_suffix(dotted: str, suffixes: tuple[str, ...]) -> str | None:
    for suf in suffixes:
        if dotted == suf or dotted.endswith("." + suf):
            return suf
    return None


def _sensitive_hint_for_name(raw_name: str) -> str | None:
    low = raw_name.lower()
    if any(ok in low for ok in _TOKEN_COUNT_ALLOWLIST):
        return None
    for hint in _SENSITIVE_HINTS:
        if hint in low:
            return hint
    return None


def _contains_yield_direct(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Return True if func_node itself yields (ignoring nested functions/classes)."""
    stack: list[ast.AST] = list(func_node.body)
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.Yield, ast.YieldFrom)):
            return True
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(ast.iter_child_nodes(cur))
    return False


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare):
        return False
    if len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq) or len(test.comparators) != 1:
        return False
    left, right = test.left, test.comparators[0]
    return (
        isinstance(left, ast.Name)
        and left.id == "__name__"
        and isinstance(right, ast.Constant)
        and right.value == "__main__"
    ) or (
        isinstance(right, ast.Name)
        and right.id == "__name__"
        and isinstance(left, ast.Constant)
        and left.value == "__main__"
    )


def _match_frameworks(imports: list[str]) -> list[str]:
    found: set[str] = set()
    for mod in imports:
        if mod in _FRAMEWORK_ROOTS:
            found.add(_FRAMEWORK_ROOTS[mod])
            continue
        root = mod.split(".", 1)[0]
        if root in _FRAMEWORK_ROOTS:
            found.add(_FRAMEWORK_ROOTS[root])
        elif mod.startswith("langchain"):
            found.add("langchain")
    return sorted(found)


def _resolve_call_name(
    call: ast.Call,
    alias_map: dict[str, str],
) -> str | None:
    dotted = _dotted_name(call.func)
    if not dotted:
        return None
    head, sep, tail = dotted.partition(".")
    if head in alias_map:
        return alias_map[head] + (sep + tail if sep else "")
    return dotted


def _collect_imports(tree: ast.Module) -> tuple[list[str], list[str], dict[str, str], dict[str, str]]:
    imports: set[str] = set()
    tracenest_imports: set[str] = set()
    alias_map: dict[str, str] = {}
    tn_symbols: dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
                local = alias.asname or alias.name.split(".")[0]
                alias_map[local] = alias.name if alias.asname else alias.name.split(".")[0]
                if alias.name == "tracenest" or alias.name.startswith("tracenest."):
                    tracenest_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            imports.add(node.module)
            if node.module == "tracenest" or node.module.startswith("tracenest."):
                tracenest_imports.add(node.module)
            for alias in node.names:
                if alias.name == "*":
                    continue
                local = alias.asname or alias.name
                full = f"{node.module}.{alias.name}"
                alias_map[local] = full
                if node.module in ("tracenest", "tracenest.sdk") and alias.name in _TRACENEST_APIS:
                    tn_symbols[local] = alias.name
    return sorted(imports), sorted(tracenest_imports), alias_map, tn_symbols


def _scan_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    rel_path: str,
    symbol: str,
    alias_map: dict[str, str],
    tn_symbols: dict[str, str],
    frameworks: list[str],
) -> tuple[list[dict[str, Any]], set[str]]:
    is_async = isinstance(node, ast.AsyncFunctionDef)
    is_gen = _contains_yield_direct(node)
    candidates: list[dict[str, Any]] = []
    tn_calls_seen: set[str] = set()

    # Decorator signals (tool, function_tool, observe).
    has_observe = False
    is_tool_dec = False
    dec_signals: list[str] = []
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        resolved = _dotted_name(target)
        if not resolved:
            continue
        head, sep, tail = resolved.partition(".")
        mapped = (alias_map[head] + (sep + tail if sep else "")) if head in alias_map else resolved
        leaf = mapped.rsplit(".", 1)[-1]
        if mapped in ("tracenest.observe", "tracenest.sdk.observe") or (
            tn_symbols.get(resolved) == "observe"
        ):
            has_observe = True
            tn_calls_seen.add("observe")
            dec_signals.append("decorator:tracenest.observe")
        elif leaf in _TOOL_DECORATORS:
            is_tool_dec = True
            dec_signals.append(f"decorator:@{leaf}")

    # Sensitive parameter name hints (fixed allowlist labels only, never values).
    param_hints: set[str] = set()
    all_args = [
        *node.args.posonlyargs,
        *node.args.args,
        *node.args.kwonlyargs,
    ]
    if node.args.vararg:
        all_args.append(node.args.vararg)
    if node.args.kwarg:
        all_args.append(node.args.kwarg)
    for arg in all_args:
        hint = _sensitive_hint_for_name(arg.arg)
        if hint:
            param_hints.add(hint)

    # Walk direct body (excluding nested FunctionDef/ClassDef so calls map to owning symbol).
    call_signals: list[str] = []
    risk_flags: set[str] = set()
    has_llm = False
    has_ambig_llm = False
    has_runner = False
    has_graph = False
    has_thread = False
    has_async_conc = False
    has_stream = False
    has_async_for = False

    if param_hints:
        for h in sorted(param_hints):
            risk_flags.add(f"sensitive_param_hint:{h}")
    if is_gen:
        has_stream = True
        risk_flags.add("generator_output_not_auto_captured")

    stack: list[ast.AST] = list(node.body)
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(cur, ast.AsyncFor):
            has_async_for = True
            call_signals.append("syntax:async_for")
        elif isinstance(cur, ast.Call):
            resolved = _resolve_call_name(cur, alias_map)
            if resolved:
                if resolved.startswith(("tracenest.", "tracenest.sdk.")):
                    api_name = resolved.rsplit(".", 1)[-1]
                    if api_name in _TRACENEST_APIS:
                        tn_calls_seen.add(api_name)
                llm_hit = _matches_suffix(resolved, _LLM_CALL_SUFFIXES)
                if llm_hit:
                    has_llm = True
                    call_signals.append(f"call:{llm_hit}")
                runner_hit = _matches_suffix(resolved, _RUNNER_CALL_SUFFIXES)
                if runner_hit:
                    has_runner = True
                    call_signals.append(f"call:{runner_hit}")
                    if runner_hit.endswith("run_streamed"):
                        has_stream = True
                        risk_flags.add("streaming_output_not_auto_captured")
                ambig_hit = _matches_suffix(resolved, _AMBIGUOUS_CALL_SUFFIXES)
                if ambig_hit:
                    has_ambig_llm = True
                    call_signals.append(f"call:{ambig_hit}")
                    if ambig_hit in ("stream", "astream"):
                        has_stream = True
                        risk_flags.add("streaming_output_not_auto_captured")
                graph_hit = _matches_suffix(resolved, _GRAPH_CALL_SUFFIXES)
                if graph_hit:
                    has_graph = True
                    call_signals.append(f"call:{graph_hit}")
                thread_hit = _matches_suffix(resolved, _THREAD_PROC_SUFFIXES)
                if thread_hit:
                    has_thread = True
                    call_signals.append(f"concurrency:{thread_hit}")
                    risk_flags.add("contextvar_thread_loss")
                async_hit = _matches_suffix(resolved, _ASYNC_CONCURRENCY_SUFFIXES)
                if async_hit:
                    has_async_conc = True
                    call_signals.append(f"concurrency:{async_hit}")
                    if async_hit == "asyncio.to_thread":
                        risk_flags.add("contextvar_thread_loss")
            for kw in cur.keywords:
                if (
                    kw.arg == "stream"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    has_stream = True
                    call_signals.append("kwarg:stream=True")
                    risk_flags.add("streaming_output_not_auto_captured")
        elif isinstance(cur, ast.Name) and isinstance(cur.ctx, ast.Store):
            hint = _sensitive_hint_for_name(cur.id)
            if hint:
                risk_flags.add(f"sensitive_var_hint:{hint}")
        stack.extend(ast.iter_child_nodes(cur))

    all_signals = sorted(set(dec_signals + call_signals))
    end_line = node.end_lineno or node.lineno

    def _emit(
        kind: str,
        confidence: str,
        recommended: str,
        extra_signals: list[str] | None = None,
        extra_risks: set[str] | None = None,
    ) -> None:
        sigs = sorted(set(all_signals + (extra_signals or [])))
        risks = sorted(risk_flags | (extra_risks or set()))
        candidates.append({
            "path": rel_path,
            "line": node.lineno,
            "end_line": end_line,
            "symbol": symbol,
            "kind": kind,
            "is_async": is_async,
            "is_generator": is_gen,
            "confidence": confidence,
            "signals": sigs,
            "risk_flags": risks,
            "recommended_action": recommended,
        })

    if has_observe:
        _emit("existing_span", "high", "verify_existing_span_metadata")
    if is_tool_dec:
        _emit("tool_call", "high", "wrap_with_observe_tool")
    if has_llm or has_runner:
        action = (
            "wrap_with_start_span_manual_usage_and_stream_accumulation"
            if has_stream
            else "wrap_with_start_span_manual_usage"
        )
        _emit("llm_call", "high", action)
    elif has_ambig_llm and frameworks:
        _emit("llm_call", "medium", "inspect_and_wrap_with_start_span")
    elif has_ambig_llm:
        _emit("llm_call", "low", "inspect_call_target_before_instrumenting")
    if has_graph:
        _emit("graph_node", "medium", "wrap_registered_nodes_manually")
    if has_thread:
        _emit("thread_boundary", "high", "propagate_copy_context_or_parent")
    if has_async_conc and not has_thread:
        _emit("async_concurrency", "medium", "verify_asyncio_context_isolation")
    if has_stream and not (has_llm or has_runner or has_ambig_llm):
        _emit(
            "streaming_call",
            "medium" if (is_gen or has_async_for) else "low",
            "capture_final_output_and_usage_manually",
        )
    if not candidates and risk_flags:
        _emit(
            "sensitive_inputs",
            "medium",
            "review_capture_inputs_or_ignore_args",
        )
    if (
        not candidates
        and not symbol.startswith("_")
        and (has_async_for or "agent" in symbol.lower() or "workflow" in symbol.lower())
    ):
        _emit(
            "entrypoint",
            "low",
            "review_as_potential_workflow_entrypoint",
            extra_signals=["name_heuristic"],
        )

    return candidates, tn_calls_seen


def _scan_module(
    tree: ast.Module,
    rel_path: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], set[str]]:
    imports, tn_imports, alias_map, tn_symbols = _collect_imports(tree)
    frameworks = _match_frameworks(imports)
    has_main_guard = any(
        isinstance(node, ast.If) and _is_main_guard(node) for node in tree.body
    )
    candidates: list[dict[str, Any]] = []
    tn_calls: set[str] = set()

    def _visit_block(stmts: list[ast.stmt], prefix: str) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                sym = f"{prefix}.{stmt.name}" if prefix else stmt.name
                found, calls = _scan_function(
                    stmt,
                    rel_path=rel_path,
                    symbol=sym,
                    alias_map=alias_map,
                    tn_symbols=tn_symbols,
                    frameworks=frameworks,
                )
                candidates.extend(found)
                tn_calls.update(calls)
                _visit_block(stmt.body, sym)
            elif isinstance(stmt, ast.ClassDef):
                sym = f"{prefix}.{stmt.name}" if prefix else stmt.name
                _visit_block(stmt.body, sym)

    _visit_block(tree.body, "")

    # Module-level TraceHarbor API calls (e.g. init() / flush() at top level or __main__).
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            resolved = _resolve_call_name(node, alias_map)
            if resolved and resolved.startswith(("tracenest.", "tracenest.sdk.")):
                api_name = resolved.rsplit(".", 1)[-1]
                if api_name in _TRACENEST_APIS:
                    tn_calls.add(api_name)
            elif isinstance(node.func, ast.Name) and node.func.id in tn_symbols:
                tn_calls.add(alias_map.get(node.func.id, node.func.id).rsplit(".", 1)[-1])

    if has_main_guard:
        main_node = next(n for n in tree.body if isinstance(n, ast.If) and _is_main_guard(n))
        candidates.append({
            "path": rel_path,
            "line": main_node.lineno,
            "end_line": main_node.end_lineno or main_node.lineno,
            "symbol": "__main__",
            "kind": "entrypoint",
            "is_async": False,
            "is_generator": False,
            "confidence": "high",
            "signals": ["syntax:main_guard"],
            "risk_flags": ["ensure_flush_before_exit"] if "flush" not in tn_calls else [],
            "recommended_action": "review_init_trace_and_flush",
        })

    file_entry = {
        "path": rel_path,
        "parse_error": None,
        "imports": imports,
        "framework_import_signals": frameworks,
        "tracenest_imports": tn_imports,
        "tracenest_calls": sorted(tn_calls),
        "has_main_guard": has_main_guard,
    }
    return file_entry, candidates, tn_calls


def scan_repo(
    root: Path,
    *,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_files: int = DEFAULT_MAX_FILES,
) -> dict[str, Any]:
    """Scan Python files under root using AST only and return tracenest.scan v1 JSON."""
    if not root.exists():
        raise FileNotFoundError(f"Scan root does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Scan root is not a directory: {root}")

    root_resolved = root.resolve()
    files_out: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    candidates: list[dict[str, Any]] = []
    all_frameworks: set[str] = set()
    all_tn_calls: set[str] = set()
    existing_tracenest = False
    scanned_count = 0

    for dirpath, dirnames, filenames in os.walk(root_resolved, topdown=True, followlinks=False):
        dp = Path(dirpath)
        keep_dirs: list[str] = []
        for dname in sorted(dirnames):
            full_d = dp / dname
            rel_d = full_d.relative_to(root_resolved).as_posix()
            if full_d.is_symlink():
                skipped.append({"path": rel_d, "reason": "symlink_skipped"})
            elif _is_excluded_dir(dname):
                skipped.append({"path": rel_d, "reason": "excluded_dir"})
            else:
                keep_dirs.append(dname)
        dirnames[:] = keep_dirs

        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            full_f = dp / fname
            rel_f = full_f.relative_to(root_resolved).as_posix()
            if full_f.is_symlink():
                skipped.append({"path": rel_f, "reason": "symlink_skipped"})
                continue
            if scanned_count >= max_files:
                skipped.append({"path": rel_f, "reason": "max_files_limit"})
                continue
            try:
                size = full_f.stat().st_size
            except OSError:
                skipped.append({"path": rel_f, "reason": "stat_error"})
                continue
            if size > max_file_bytes:
                skipped.append({"path": rel_f, "reason": "exceeds_max_bytes"})
                continue
            try:
                source = full_f.read_bytes().decode("utf-8-sig")
            except UnicodeDecodeError:
                skipped.append({"path": rel_f, "reason": "invalid_utf8"})
                continue
            except OSError:
                skipped.append({"path": rel_f, "reason": "read_error"})
                continue

            scanned_count += 1
            try:
                tree = ast.parse(source, filename=rel_f)
            except SyntaxError as exc:
                files_out.append({
                    "path": rel_f,
                    "parse_error": f"SyntaxError at line {exc.lineno}",
                    "imports": [],
                    "framework_import_signals": [],
                    "tracenest_imports": [],
                    "tracenest_calls": [],
                    "has_main_guard": False,
                })
                continue

            fentry, cands, tn_calls = _scan_module(tree, rel_f)
            files_out.append(fentry)
            candidates.extend(cands)
            all_frameworks.update(fentry["framework_import_signals"])
            all_tn_calls.update(tn_calls)
            if fentry["tracenest_imports"] or tn_calls:
                existing_tracenest = True

    files_out.sort(key=lambda x: x["path"])
    skipped.sort(key=lambda x: (x["path"], x["reason"]))
    candidates.sort(key=lambda c: (c["path"], c["line"], c["kind"], c["symbol"]))
    indexed_candidates = [
        {"id": f"cand_{idx:03d}", **cand}
        for idx, cand in enumerate(candidates, start=1)
    ]

    concurrency_risks = sum(
        1 for c in indexed_candidates if "contextvar_thread_loss" in c["risk_flags"]
    )
    streaming_sites = sum(
        1
        for c in indexed_candidates
        if c["kind"] == "streaming_call"
        or "streaming_output_not_auto_captured" in c["risk_flags"]
        or "generator_output_not_auto_captured" in c["risk_flags"]
    )

    return {
        "schema": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "scan_root": root_resolved.name,
        "summary": {
            "files_scanned": len(files_out),
            "files_skipped": len(skipped),
            "existing_tracenest": existing_tracenest,
            "tracenest_calls_found": sorted(all_tn_calls),
            "framework_import_signals": sorted(all_frameworks),
            "candidate_count": len(indexed_candidates),
            "concurrency_risks": concurrency_risks,
            "streaming_sites": streaming_sites,
        },
        "files": files_out,
        "skipped": skipped,
        "candidates": indexed_candidates,
        "limitations": [
            "Static AST scan only; target code was never imported or executed.",
            "Import signals indicate imported modules, not proof of runtime execution.",
            "The module name 'agents' is flagged as 'openai_agents_possible' because unrelated "
            "local packages may share that name.",
            "Dynamic dispatch, runtime tool registries, and monkeypatching require AI-assisted "
            "source inspection.",
            "No raw source lines, string literals, default values, or environment variables are "
            "emitted.",
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only stdlib AST scanner for planning TraceHarbor instrumentation. "
            "Never imports or executes target code."
        )
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        type=Path,
        help="Target Python project directory (default: current directory).",
    )
    parser.add_argument(
        "--max-file-bytes",
        type=int,
        default=DEFAULT_MAX_FILE_BYTES,
        help="Skip Python files larger than this byte limit (default: 1048576).",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=DEFAULT_MAX_FILES,
        help="Maximum number of Python files to scan (default: 500).",
    )
    parser.add_argument("--output", "-o", type=Path, help="Optional JSON output file path.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.max_file_bytes < 1 or args.max_files < 1:
        sys.stderr.write("Error: --max-file-bytes and --max-files must be >= 1.\n")
        return 1
    try:
        report = scan_repo(
            args.root,
            max_file_bytes=args.max_file_bytes,
            max_files=args.max_files,
        )
    except (FileNotFoundError, NotADirectoryError, OSError) as exc:
        sys.stderr.write(f"Error: {exc}\n")
        return 1

    rendered = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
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
