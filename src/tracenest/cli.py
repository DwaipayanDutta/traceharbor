"""TraceHarbor command line interface (Typer). No shell-specific features are used."""

from __future__ import annotations

import json
import subprocess  # noqa: S404
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import typer

from tracenest._version import __version__
from tracenest.config import (
    ConfigError,
    Settings,
    load_settings,
    save_settings,
    set_dotted,
)

app = typer.Typer(add_completion=False, no_args_is_help=False,
                  help="TraceHarbor - local-first debugging workbench for AI agents.")
config_app = typer.Typer(help="Show or change configuration.")
projects_app = typer.Typer(help="Manage projects.")
traces_app = typer.Typer(help="Inspect and manage traces.")
keys_app = typer.Typer(help="Manage project API keys (needed only for remote ingestion).")
app.add_typer(config_app, name="config")
app.add_typer(projects_app, name="projects")
app.add_typer(traces_app, name="traces")
app.add_typer(keys_app, name="keys")

DataDir = Annotated[Path | None, typer.Option("--data-dir", envvar="TRACENEST_DATA_DIR",
                                                 help="Data directory (default: ~/.tracenest).")]


def fail(msg: str, code: int = 1) -> typer.Exit:
    typer.secho(f"Error: {msg}", fg=typer.colors.RED, err=True)
    return typer.Exit(code)


def _settings(data_dir: Path | None, **over: Any) -> Settings:
    try:
        return load_settings(data_dir, **over)
    except ConfigError as exc:
        raise fail(str(exc)) from exc


def _services(settings: Settings):  # type: ignore[no-untyped-def]
    from tracenest.artifacts.store import ArtifactStore
    from tracenest.storage.database import Database, DatabaseError

    try:
        return Database(settings), ArtifactStore(settings.artifacts_dir)
    except DatabaseError as exc:
        raise fail(str(exc)) from exc


@app.callback(invoke_without_command=True)
def main_callback(ctx: typer.Context) -> None:
    if ctx.invoked_subcommand is None:
        typer.echo(f"TraceHarbor {__version__} - Observe. Debug. Replay. Evaluate.\n")
        typer.echo(ctx.get_help())


@app.command()
def version() -> None:
    """Print the installed version."""
    typer.echo(f"tracenest {__version__}")


@app.command()
def start(
    host: Annotated[str | None, typer.Option(help="Bind address (default 127.0.0.1).")] = None,
    port: Annotated[int | None, typer.Option(help="Port (default 7331).")] = None,
    data_dir: DataDir = None,
    no_browser: Annotated[bool, typer.Option("--no-browser", help="Do not open a browser.")] = False,
    detach: Annotated[bool, typer.Option("--detach", "-d", help="Run in the background.")] = False,
    log_level: Annotated[str | None, typer.Option(help="DEBUG, INFO, WARNING, ERROR.")] = None,
    allow_remote: Annotated[bool, typer.Option("--allow-remote", help="Allow binding to non-local addresses.")] = False,
) -> None:
    """Start the TraceHarbor server and dashboard."""
    from tracenest import server as srv

    s = _settings(data_dir, host=host, port=port, log_level=log_level, allow_remote=True if allow_remote else None)
    try:
        if detach:
            _start_detached(s, open_browser=not no_browser)
            return
        srv.serve(s, open_browser=not no_browser and s.open_browser)
    except srv.ServerError as exc:
        raise fail(str(exc)) from exc
    except KeyboardInterrupt:
        typer.echo("\nStopped.")


def _start_detached(s: Settings, *, open_browser: bool) -> None:
    from tracenest import server as srv

    srv.preflight(s)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "tracenest", "start", "--no-browser", "--host", s.host, "--port", str(s.port),
           "--data-dir", str(s.data_dir), "--log-level", s.log_level]
    if s.allow_remote:
        cmd.append("--allow-remote")
    log_path = s.data_dir / "tracenest.log"
    kwargs: dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with open(log_path, "ab") as log:  # noqa: PTH123
        proc = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, **kwargs)  # noqa: S603
    for _ in range(100):
        if srv.probe_health(s.host, s.port, 0.5):
            typer.echo(srv.banner(s) + f"\nRunning in the background (pid {proc.pid}). Stop with `tracenest stop`.")
            if open_browser:
                import webbrowser

                webbrowser.open(s.url)
            return
        if proc.poll() is not None:
            break
        time.sleep(0.15)
    tail = ""
    try:
        tail = "\n".join(log_path.read_text(errors="replace").splitlines()[-8:])
    except OSError:
        pass
    raise fail(f"The background server failed to start. Log ({log_path}):\n{tail}")


@app.command()
def stop(data_dir: DataDir = None, force: Annotated[bool, typer.Option("--force")] = False) -> None:
    """Stop the background/managed TraceHarbor server (never touches other processes)."""
    from tracenest import server as srv

    s = _settings(data_dir)
    try:
        typer.echo(srv.stop(s, force=force))
    except srv.ServerError as exc:
        raise fail(str(exc)) from exc


@app.command()
def status(data_dir: DataDir = None) -> None:
    """Show whether TraceHarbor is running."""
    from tracenest import server as srv

    s = _settings(data_dir)
    run = srv.running_instance(s)
    if not run:
        typer.echo("TraceHarbor is not running.")
        typer.echo(f"Storage: {s.data_dir}")
        raise typer.Exit(1)
    info, health = run
    typer.echo(f"TraceHarbor is running (pid {info['pid']})")
    typer.echo(f"Dashboard: http://{info['host']}:{info['port']}")
    typer.echo(f"Started:   {info.get('started_at')}")
    typer.echo(f"Version:   {health.get('version')}  schema: {health.get('schema_revision')}")
    typer.echo(f"Storage:   {s.data_dir}")


@app.command()
def doctor(data_dir: DataDir = None, port: Annotated[int | None, typer.Option()] = None) -> None:
    """Diagnose installation, storage and port problems."""
    from tracenest import server as srv
    from tracenest.api.app import dist_dir
    from tracenest.storage.database import (
        current_revision,
        head_revision,
        make_engine,
        sqlite_integrity_problem,
    )

    s = _settings(data_dir, port=port)
    results: list[tuple[bool, str, str]] = []

    def check(ok: bool, name: str, detail: str) -> None:
        results.append((ok, name, detail))

    check(sys.version_info >= (3, 11), "Python version", sys.version.split()[0] + " (need >= 3.11)")
    try:
        s.data_dir.mkdir(parents=True, exist_ok=True)
        (s.data_dir / ".doctor").write_text("x")
        (s.data_dir / ".doctor").unlink()
        check(True, "Data directory writable", str(s.data_dir))
    except OSError as exc:
        check(False, "Data directory writable", f"{s.data_dir}: {exc}")
    free = srv.disk_free_mb(s.data_dir)
    check(free > 100, "Free disk space", f"{free:.0f} MB")
    if s.is_sqlite:
        problem = sqlite_integrity_problem(s.data_dir / "tracenest.db")
        check(problem is None, "SQLite integrity", problem or "ok")
        if problem is None and (s.data_dir / "tracenest.db").exists():
            rev, head = current_revision(make_engine(s)), head_revision()
            check(rev == head, "Schema migrations", f"db={rev} head={head}" + ("" if rev == head else " (run `tracenest start` to migrate)"))
    idx = dist_dir() / "index.html"
    check(idx.is_file(), "Bundled web UI", str(idx) if idx.is_file() else "missing - reinstall the wheel")
    run = srv.running_instance(s)
    if run:
        check(True, "Server", f"running, pid {run[0]['pid']}")
    else:
        busy = srv.port_in_use(s.host, s.port)
        check(not busy, f"Port {s.port} available", "in use by another program" if busy else "free")
    for ok, name, detail in results:
        typer.echo(f"[{'ok' if ok else '!!'}] {name}: {detail}")
    if not all(r[0] for r in results):
        raise typer.Exit(1)
    typer.echo("\nAll checks passed.")


# --------------------------------------------------------------------- config
@config_app.command("show")
def config_show(data_dir: DataDir = None) -> None:
    """Print the effective configuration as JSON."""
    s = _settings(data_dir)
    d = s.public_dict()
    d["data_dir"] = str(s.data_dir)
    typer.echo(json.dumps(d, indent=2))


@config_app.command("set")
def config_set(key: str, value: str, data_dir: DataDir = None) -> None:
    """Set a value, e.g. `tracenest config set port 8000` or `redaction.enabled false`."""
    s = _settings(data_dir)
    try:
        new = set_dotted(s, key, value)
        save_settings(new)
    except (ConfigError, OSError) as exc:
        raise fail(str(exc)) from exc
    typer.echo(f"{key} = {value}  (saved to {s.config_file})")


# ------------------------------------------------------------------- projects
@projects_app.command("list")
def projects_list(data_dir: DataDir = None) -> None:
    from sqlalchemy import select

    from tracenest.storage.models import Project

    db, _ = _services(_settings(data_dir))
    with db.session() as session:
        rows = session.scalars(select(Project).order_by(Project.created_at)).all()
        typer.echo(f"{'SLUG':<24} {'NAME':<28} CREATED")
        for p in rows:
            typer.echo(f"{p.slug:<24} {p.name:<28} {p.created_at:%Y-%m-%d %H:%M}")


@projects_app.command("create")
def projects_create(name: str, slug: Annotated[str | None, typer.Option()] = None,
                    description: Annotated[str | None, typer.Option()] = None, data_dir: DataDir = None) -> None:
    import re

    from sqlalchemy import select

    from tracenest.schemas.events import SLUG_PATTERN
    from tracenest.storage.models import Project

    slug = slug or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"
    if not re.match(SLUG_PATTERN, slug):
        raise fail(f"Invalid slug '{slug}' (use lowercase letters, digits, '-' and '_').")
    db, _ = _services(_settings(data_dir))
    with db.session() as session:
        if session.scalar(select(Project).where(Project.slug == slug)):
            raise fail(f"Project '{slug}' already exists.")
        session.add(Project(name=name, slug=slug, description=description))
    typer.echo(f"Created project '{slug}'.")


# --------------------------------------------------------------------- traces
@traces_app.command("list")
def traces_list(project: Annotated[str | None, typer.Option()] = None,
                status: Annotated[str | None, typer.Option()] = None,
                limit: Annotated[int, typer.Option(min=1, max=1000)] = 20,
                data_dir: DataDir = None, as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    from tracenest.core import tracing

    db, _ = _services(_settings(data_dir))
    with db.session() as session:
        total, rows = tracing.list_traces(session, project_slug=project, status=status, limit=limit)
        if as_json:
            typer.echo(json.dumps([tracing.trace_to_dict(t, s, e) for t, s, e in rows], default=str, indent=2))
            return
        typer.echo(f"{'TRACE ID':<34} {'NAME':<28} {'STATUS':<9} {'DUR(ms)':>9} {'SPANS':>5} {'ERR':>3}")
        for t, _slug, _env in rows:
            dur = f"{t.duration_ms:.1f}" if t.duration_ms is not None else "-"
            typer.echo(f"{t.id:<34} {t.name[:27]:<28} {t.status:<9} {dur:>9} {t.span_count:>5} {t.error_count:>3}")
        typer.echo(f"\n{len(rows)} of {total} traces")


@traces_app.command("show")
def traces_show(trace_id: str, data_dir: DataDir = None) -> None:
    """Print a trace as an indented span tree."""
    from tracenest.core import tracing

    db, _ = _services(_settings(data_dir))
    with db.session() as session:
        t = tracing.get_trace(session, trace_id)
        if t is None:
            raise fail(f"Trace {trace_id} not found.")
        spans = tracing.list_spans(session, trace_id, limit=10000)
        typer.echo(f"{t.name}  [{t.status}]  {t.duration_ms or 0:.1f} ms  {t.span_count} spans  {t.error_count} errors")
        children: dict[str | None, list[Any]] = {}
        ids = {s.id for s in spans}
        for s in spans:
            children.setdefault(s.parent_span_id if s.parent_span_id in ids else None, []).append(s)

        def walk(parent: str | None, depth: int) -> None:
            for s in children.get(parent, []):
                err = f"  !! {s.error_type}: {s.error_message}" if s.status == "error" else ""
                typer.echo(f"{'  ' * depth}- {s.name} ({s.span_type}) [{s.status}] {s.duration_ms or 0:.1f} ms{err}")
                walk(s.id, depth + 1)

        walk(None, 1)


@traces_app.command("export")
def traces_export(trace_id: str, output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
                  fmt: Annotated[str, typer.Option("--format", "-f", help="json | markdown | pytest")] = "json",
                  no_redact: Annotated[bool, typer.Option("--no-redact", help="Skip redaction on export.")] = False,
                  data_dir: DataDir = None) -> None:
    """Export a trace as JSON bundle, Markdown report, or pytest fixture. Use `-o -` for stdout."""
    from sqlalchemy import select

    from tracenest.core import bundle, export_formats, tracing
    from tracenest.storage.models import Project

    if fmt not in ("json", "markdown", "pytest"):
        raise fail(f"Unsupported format '{fmt}' (choose json, markdown, or pytest).")
    s = _settings(data_dir)
    db, store = _services(s)
    with db.session() as session:
        t = tracing.get_trace(session, trace_id)
        if t is None:
            raise fail(f"Trace {trace_id} not found.")
        slug = session.scalar(select(Project.slug).where(Project.id == t.project_id)) or "default"
        if fmt == "markdown":
            chunks: Any = [export_formats.export_markdown(session, store, t, slug, s, redact=not no_redact)]
            default_name = f"tracenest-{trace_id[:16]}.md"
        elif fmt == "pytest":
            chunks = [export_formats.export_pytest(session, store, t, slug, s, redact=not no_redact)]
            default_name = f"test_trace_{trace_id[:16]}.py"
        else:
            chunks = bundle.export_bundle(session, store, t, slug, s, redact=not no_redact)
            default_name = f"tracenest-{trace_id[:16]}.json"
        if str(output) == "-":
            for c in chunks:
                sys.stdout.write(c)
            if fmt == "json":
                sys.stdout.write("\n")
            return
        out = output or Path(default_name)
        with open(out, "w", encoding="utf-8") as fh:  # noqa: PTH123
            for c in chunks:
                fh.write(c)
    typer.echo(f"Exported to {out}" + ("" if not no_redact else "  (NOT sanitized)"))


@traces_app.command("compare")
def traces_compare(trace_a: str, trace_b: str,
                   as_json: Annotated[bool, typer.Option("--json")] = False,
                   data_dir: DataDir = None) -> None:
    """Compare two traces side by side."""
    from sqlalchemy import select

    from tracenest.core import compare, tracing
    from tracenest.storage.models import Project

    db, store = _services(_settings(data_dir))
    with db.session() as session:
        ta = tracing.get_trace(session, trace_a)
        tb = tracing.get_trace(session, trace_b)
        if ta is None:
            raise fail(f"Trace {trace_a} not found.")
        if tb is None:
            raise fail(f"Trace {trace_b} not found.")
        slug_a = session.scalar(select(Project.slug).where(Project.id == ta.project_id))
        slug_b = session.scalar(select(Project.slug).where(Project.id == tb.project_id))
        res = compare.compare_traces(session, store, ta, tb, project_a=slug_a, project_b=slug_b)
        if as_json:
            typer.echo(json.dumps(res, default=str, indent=2))
            return
        sm = res["summary"]
        typer.echo(f"A: {ta.name} ({ta.id}) [{ta.status}]  vs  B: {tb.name} ({tb.id}) [{tb.status}]")
        typer.echo(f"Duration delta: {sm['duration_delta_ms']} ms | Spans: {sm['span_count_delta']:+d} | Errors: {sm['error_count_delta']:+d} | Changed spans: {sm['changed_spans']}")
        for sp in res["spans"]:
            tags = [sp["match_type"]]
            if sp["status_changed"]:
                tags.append("status")
            if sp["input_changed"]:
                tags.append("input")
            if sp["output_changed"]:
                tags.append("output")
            typer.echo(f"  - {sp['name']} ({sp['span_type']}): {', '.join(tags)}")


@traces_app.command("delete")
def traces_delete(trace_id: str, yes: Annotated[bool, typer.Option("--yes", "-y")] = False, data_dir: DataDir = None) -> None:
    from tracenest.core import tracing

    db, store = _services(_settings(data_dir))
    with db.session() as session:
        if tracing.get_trace(session, trace_id) is None:
            raise fail(f"Trace {trace_id} not found.")
        if not yes:
            typer.confirm(f"Delete trace {trace_id} and its artifacts?", abort=True)
        tracing.delete_traces(session, store, [trace_id])
    typer.echo("Deleted.")


@traces_app.command("prune")
def traces_prune(days: Annotated[int, typer.Option(min=1, help="Delete traces older than N days.")],
                 data_dir: DataDir = None) -> None:
    from tracenest.core import tracing

    db, store = _services(_settings(data_dir))
    with db.session() as session:
        n = tracing.prune_older_than(session, store, days)
    typer.echo(f"Deleted {n} traces older than {days} days.")


@app.command("import")
def import_cmd(file: Path, project: Annotated[str | None, typer.Option()] = None, data_dir: DataDir = None) -> None:
    """Import a trace bundle (treated as untrusted data; never executed)."""
    from tracenest.core import bundle

    s = _settings(data_dir)
    db, store = _services(s)
    try:
        raw = file.read_bytes()
        parsed = bundle.parse_bundle(raw, s.max_request_bytes)
    except OSError as exc:
        raise fail(f"Cannot read {file}: {exc}") from exc
    except bundle.BundleError as exc:
        raise fail(str(exc)) from exc
    written: list[str] = []
    try:
        with db.session() as session:
            tid = bundle.import_bundle(session, store, s, parsed, written, project_slug=project)
    except bundle.BundleError as exc:
        for k in written:
            store.delete(k)
        raise fail(str(exc)) from exc
    typer.echo(f"Imported trace {tid}.")


# ------------------------------------------------------------------- API keys
@keys_app.command("create")
def keys_create(project: str, scope: Annotated[list[str], typer.Option("--scope")] = ["ingest", "read"],  # noqa: B006
                label: Annotated[str | None, typer.Option()] = None, data_dir: DataDir = None) -> None:
    """Create an API key for remote ingestion. The key is displayed once."""
    from sqlalchemy import select

    from tracenest.security.keys import VALID_SCOPES, generate_key
    from tracenest.storage.models import APIKey, Project

    bad = sorted(set(scope) - VALID_SCOPES)
    if bad:
        raise fail(f"Unknown scope(s) {bad}; valid scopes: {', '.join(sorted(VALID_SCOPES))}.")
    db, _ = _services(_settings(data_dir))
    with db.session() as session:
        p = session.scalar(select(Project).where(Project.slug == project))
        if p is None:
            raise fail(f"Project '{project}' not found.")
        plain, hashed = generate_key()
        session.add(APIKey(project_id=p.id, key_hash=hashed, scopes=sorted(set(scope)), label=label))
    typer.echo(f"API key for '{project}' (store it now, it cannot be shown again):\n\n  {plain}\n")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
