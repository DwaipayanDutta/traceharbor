#!/usr/bin/env python3
"""Deterministic Agensi ZIP packager and validator for TraceHarbor Agent Skills.

Standard library only. Builds dist/TraceHarbor-Agent-Skills.zip from skills/
and validates structure, frontmatter, standalone stdlib scripts, secret hygiene,
absolute paths, claim accuracy, and isolated temp-directory execution.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = REPO_ROOT / "skills"
DEFAULT_OUTPUT = REPO_ROOT / "dist" / "TraceHarbor-Agent-Skills.zip"

EXPECTED_FILES = (
    "README.md",
    "LICENSE.txt",
    "traceharbor-instrument/SKILL.md",
    "traceharbor-instrument/scripts/scan_agent_repo.py",
    "traceharbor-instrument/references/sdk-cheatsheet.md",
    "traceharbor-forensics/SKILL.md",
    "traceharbor-forensics/scripts/analyze_bundle.py",
    "traceharbor-forensics/references/bundle-schema-v1.md",
)

ALLOWED_EXTENSIONS = frozenset({".md", ".txt", ".py", ".json", ".yaml", ".yml"})
MAX_FILES = 999
MAX_ZIP_BYTES = 50 * 1024 * 1024
FIXED_ZIP_DATE = (2026, 1, 1, 0, 0, 0)

_SKILL_NAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_SECRET_PATTERNS = (
    ("openai_anthropic_key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("slack_token", re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("jwt", re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
    ("bearer_token", re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
_ABS_PATH_PATTERNS = (
    re.compile(r"/home/[A-Za-z0-9_.\-]+/"),
    re.compile(r"/Users/[A-Za-z0-9_.\-]+/"),
    re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9_.\-]+\\"),
    re.compile(r"/var/folders/"),
)
_FRAMEWORK_RE = re.compile(
    r"(?i)\b(langchain|langgraph|crewai|openai\s+agents\s+sdk|otlp|opentelemetry)\b"
)
_CLAIM_RE = re.compile(r"(?i)\b(native|automatic|auto-instrument|built-in|drop-in)\b")
_NEGATION_RE = re.compile(r"(?i)\b(not|no|never|without|none|unsupported|avoid|do\s+not)\b")
_BANNED_PARTS = frozenset({
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "site-packages",
    "dist",
    "build",
})


class ValidationError(Exception):
    """Raised when the skill pack fails any packaging or safety check."""


def _parse_frontmatter(text: str, label: str) -> dict[str, Any]:
    """Minimal stdlib YAML frontmatter parser supporting scalars, lists, and nested maps."""
    if not text.startswith("---\n"):
        raise ValidationError(f"{label}: missing YAML frontmatter opening '---'")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValidationError(f"{label}: missing YAML frontmatter closing '---'")
    block = text[4:end]
    result: dict[str, Any] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        if raw.startswith((" ", "\t")):
            raise ValidationError(f"{label}: unexpected indentation in frontmatter line {i + 2}")
        if ":" not in raw:
            raise ValidationError(f"{label}: invalid frontmatter line {i + 2}: {raw!r}")
        key, val = raw.split(":", 1)
        key = key.strip()
        val = val.strip()
        if val:
            result[key] = _strip_quotes(val)
            i += 1
            continue
        # Parse nested mapping or list.
        i += 1
        nested: dict[str, Any] = {}
        while i < len(lines):
            sub = lines[i]
            if not sub.strip() or sub.strip().startswith("#"):
                i += 1
                continue
            if not sub.startswith("  "):
                break
            sub_stripped = sub.strip()
            if ":" not in sub_stripped:
                raise ValidationError(f"{label}: invalid nested frontmatter line {i + 2}")
            sk, sv = sub_stripped.split(":", 1)
            sk = sk.strip()
            sv = sv.strip()
            if sv:
                nested[sk] = _strip_quotes(sv)
                i += 1
            else:
                items: list[str] = []
                i += 1
                while i < len(lines):
                    item_line = lines[i]
                    if not item_line.strip():
                        i += 1
                        continue
                    if item_line.startswith("    - "):
                        items.append(_strip_quotes(item_line.strip()[2:].strip()))
                        i += 1
                    else:
                        break
                nested[sk] = items
        result[key] = nested
    return result


def _strip_quotes(val: str) -> str:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
        return val[1:-1]
    return val


def build_zip(skills_dir: Path, output_path: Path) -> Path:
    """Create a deterministic ZIP containing only EXPECTED_FILES from skills_dir."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    for rel in EXPECTED_FILES:
        src = skills_dir / rel
        if src.is_symlink():
            raise ValidationError(f"Refusing to pack symlink: {rel}")
        if not src.is_file():
            raise ValidationError(f"Missing required pack file: {src}")

    tmp = output_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for rel in sorted(EXPECTED_FILES):
                src = skills_dir / rel
                data = src.read_bytes()
                zi = zipfile.ZipInfo(filename=rel, date_time=FIXED_ZIP_DATE)
                zi.compress_type = zipfile.ZIP_DEFLATED
                mode = 0o755 if rel.endswith(".py") else 0o644
                zi.external_attr = (stat.S_IFREG | mode) << 16
                zf.writestr(zi, data)
        tmp.replace(output_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return output_path


def _check_standalone_script(rel: str, text: str) -> None:
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError as exc:
        raise ValidationError(f"{rel}: SyntaxError at line {exc.lineno}") from exc
    stdlib = sys.stdlib_module_names | {"__future__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top not in stdlib:
                    raise ValidationError(f"{rel}: non-stdlib import {alias.name!r}")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                raise ValidationError(f"{rel}: relative import is forbidden in standalone scripts")
            if node.module:
                top = node.module.split(".", 1)[0]
                if top not in stdlib:
                    raise ValidationError(f"{rel}: non-stdlib import {node.module!r}")


def _check_claims(rel: str, text: str) -> None:
    """Flag lines claiming native/automatic support for unsupported frameworks."""
    if not rel.endswith(".md"):
        return
    for lineno, line in enumerate(text.splitlines(), start=1):
        if _CLAIM_RE.search(line) and _FRAMEWORK_RE.search(line):
            if not _NEGATION_RE.search(line):
                raise ValidationError(
                    f"{rel}:{lineno}: potential unsupported native-integration claim: {line.strip()}"
                )


def validate_zip(zip_path: Path) -> dict[str, Any]:
    """Run all Agensi packaging, security, and isolated execution checks on zip_path."""
    if not zip_path.is_file():
        raise ValidationError(f"ZIP file not found: {zip_path}")
    size = zip_path.stat().st_size
    if size >= MAX_ZIP_BYTES:
        raise ValidationError(f"ZIP exceeds 50 MB limit ({size} bytes)")

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ValidationError(f"Corrupt ZIP entry: {bad}")
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            raise ValidationError(f"ZIP has {len(infos)} entries (limit {MAX_FILES})")

        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            raise ValidationError("ZIP contains duplicate entry names")
        if set(names) != set(EXPECTED_FILES):
            extra = sorted(set(names) - set(EXPECTED_FILES))
            missing = sorted(set(EXPECTED_FILES) - set(names))
            raise ValidationError(f"Unexpected ZIP entries: extra={extra} missing={missing}")

        for info in infos:
            rel = info.filename
            if rel.startswith("/") or ".." in Path(rel).parts:
                raise ValidationError(f"Unsafe ZIP path: {rel}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValidationError(f"Symlink entry forbidden in ZIP: {rel}")
            if any(part in _BANNED_PARTS or part.startswith("dist-") for part in Path(rel).parts):
                raise ValidationError(f"Banned directory component in ZIP path: {rel}")
            ext = Path(rel).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                raise ValidationError(f"Disallowed or missing extension on {rel!r}")
            raw = zf.read(rel)
            if b"\x00" in raw:
                raise ValidationError(f"Binary null byte detected in {rel}")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValidationError(f"Non-UTF-8 content in {rel}") from exc

            for pat_name, pat in _SECRET_PATTERNS:
                if pat.search(text):
                    raise ValidationError(f"Secret-like pattern ({pat_name}) found in {rel}")
            for pat in _ABS_PATH_PATTERNS:
                if pat.search(text):
                    raise ValidationError(f"Absolute local filesystem path found in {rel}")
            if rel.endswith(".py"):
                _check_standalone_script(rel, text)
            if rel.endswith("SKILL.md"):
                fm = _parse_frontmatter(text, rel)
                name = fm.get("name")
                desc = fm.get("description")
                compat = fm.get("compatibility")
                if not isinstance(name, str) or not _SKILL_NAME_RE.match(name):
                    raise ValidationError(f"{rel}: invalid frontmatter 'name': {name!r}")
                if not isinstance(desc, str) or not (1 <= len(desc) <= 1024):
                    raise ValidationError(f"{rel}: invalid frontmatter 'description'")
                if compat is not None and (not isinstance(compat, str) or len(compat) > 500):
                    raise ValidationError(f"{rel}: frontmatter 'compatibility' exceeds 500 chars")
            if rel == "README.md" and not text.startswith("# "):
                raise ValidationError("README.md must start with a '# ' pack title heading")
            _check_claims(rel, text)

        # Extract to a fresh temp directory and execute both scripts in isolated stdlib mode.
        with tempfile.TemporaryDirectory(prefix="agensi-validate-") as td:
            work = Path(td)
            extract = work / "pkg"
            zf.extractall(extract)

            # Test scan_agent_repo.py independently.
            sample_proj = work / "sample_proj"
            sample_proj.mkdir()
            (sample_proj / "main.py").write_text(
                "def run():\n    return 1\n\nif __name__ == '__main__':\n    run()\n",
                encoding="utf-8",
            )
            scan_out = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(extract / "traceharbor-instrument" / "scripts" / "scan_agent_repo.py"),
                    str(sample_proj),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            scan_doc = json.loads(scan_out.stdout)
            if scan_doc.get("schema") != "tracenest.scan" or scan_doc["summary"]["files_scanned"] != 1:
                raise ValidationError("Extracted scan_agent_repo.py smoke test produced unexpected JSON")

            # Test analyze_bundle.py independently (JSON + Markdown + compare).
            sample_bundle = work / "bundle.json"
            sample_bundle.write_text(
                json.dumps({
                    "format": "tracenest.bundle",
                    "version": 1,
                    "exported_by": "tracenest 0.4.0",
                    "sanitized": True,
                    "project": "smoke",
                    "trace": {
                        "id": "a" * 32,
                        "name": "smoke_trace",
                        "status": "error",
                        "started_at": "2026-12-01T10:00:00Z",
                        "ended_at": "2026-12-01T10:00:00.200Z",
                        "duration_ms": 200.0,
                        "metadata": {},
                        "tags": [],
                    },
                    "spans": [
                        {
                            "id": "1" * 16,
                            "parent_span_id": None,
                            "name": "lookup",
                            "span_type": "tool",
                            "status": "error",
                            "started_at": "2026-12-01T10:00:00Z",
                            "ended_at": "2026-12-01T10:00:00.200Z",
                            "duration_ms": 200.0,
                            "attributes": {"tool.name": "lookup"},
                            "input": {"id": "C1"},
                            "output": None,
                            "error": {"type": "KeyError", "message": "C1"},
                            "events": [],
                        }
                    ],
                }),
                encoding="utf-8",
            )
            analyzer = str(extract / "traceharbor-forensics" / "scripts" / "analyze_bundle.py")
            ana_json = subprocess.run(
                [sys.executable, "-I", analyzer, str(sample_bundle), "--format", "json"],
                capture_output=True,
                text=True,
                check=True,
            )
            ana_doc = json.loads(ana_json.stdout)
            if ana_doc.get("failure_origin", {}).get("error_type") != "KeyError":
                raise ValidationError("Extracted analyze_bundle.py JSON smoke test failed")
            ana_md = subprocess.run(
                [sys.executable, "-I", analyzer, str(sample_bundle), "--format", "markdown"],
                capture_output=True,
                text=True,
                check=True,
            )
            if "# TraceHarbor Forensics Report:" not in ana_md.stdout:
                raise ValidationError("Extracted analyze_bundle.py Markdown smoke test failed")
            cmp_md = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    analyzer,
                    "--compare",
                    str(sample_bundle),
                    str(sample_bundle),
                    "--format",
                    "markdown",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            if "# TraceHarbor Bundle Comparison" not in cmp_md.stdout:
                raise ValidationError("Extracted analyze_bundle.py compare smoke test failed")

    sha256 = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    return {
        "zip_path": str(zip_path),
        "size_bytes": size,
        "file_count": len(infos),
        "sha256": sha256,
        "files": sorted(names),
        "status": "valid",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build and validate TraceHarbor Agensi skill ZIP.")
    parser.add_argument("--skills-dir", type=Path, default=SKILLS_DIR)
    parser.add_argument("--output", "-o", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--validate-only", action="store_true")
    args = parser.parse_args(argv)

    try:
        if not args.validate_only:
            build_zip(args.skills_dir, args.output)
        summary = validate_zip(args.output)
    except ValidationError as exc:
        sys.stderr.write(f"Validation FAILED: {exc}\n")
        return 1
    except subprocess.CalledProcessError as exc:
        sys.stderr.write(f"Smoke test FAILED: {exc.stderr or exc}\n")
        return 1
    sys.stdout.write(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
