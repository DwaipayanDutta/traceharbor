import { useEffect, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronRight, GitCompareArrows, GitFork, Play, Plus, Trash2 } from "lucide-react";
import { api } from "../../lib/api";
import { fmtDate, fmtMs, shortId } from "../../lib/format";
import { Card, Empty, ErrorState, Json, Loading, StatusPill } from "../../components/ui";
import type { ReplayDiff, ReplayOut, SpanRow, TraceRow } from "../../types";

// ---------------------------------------------------------------------------
// Safety banner
// ---------------------------------------------------------------------------
function SafetyBanner({ notice }: { notice: string }) {
  return (
    <div className="flex items-start gap-2 rounded-lg border border-warn/40 bg-warn/5 px-3 py-2.5 text-sm">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warn" />
      <span className="text-warn">{notice}</span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Override editor row
// ---------------------------------------------------------------------------
interface Override { span_id: string; override_type: string; value: string }
function OverrideRow({
  ov, index, spans, onChange, onRemove,
}: {
  ov: Override; index: number; spans: SpanRow[]; onChange: (i: number, v: Override) => void; onRemove: (i: number) => void;
}) {
  return (
    <div className="flex items-start gap-2 rounded border border-line bg-raised p-2">
      <div className="flex flex-1 flex-wrap gap-2">
        {spans.length > 0 && (
          <select
            aria-label="Pick span to override"
            className="field min-w-[180px]"
            value={spans.some((s) => s.id === ov.span_id) ? ov.span_id : ""}
            onChange={(e) => onChange(index, { ...ov, span_id: e.target.value })}
          >
            <option value="">Pick span…</option>
            {spans.map((s) => (
              <option key={s.id} value={s.id}>{s.name} ({s.span_type}) · {shortId(s.id)}</option>
            ))}
          </select>
        )}
        <input
          className="field min-w-0 flex-1"
          placeholder="span_id"
          value={ov.span_id}
          onChange={(e) => onChange(index, { ...ov, span_id: e.target.value })}
        />
        <select
          className="field"
          value={ov.override_type}
          onChange={(e) => onChange(index, { ...ov, override_type: e.target.value })}
        >
          <option value="output">output</option>
          <option value="input">input</option>
          <option value="tool_response">tool_response</option>
          <option value="model_response">model_response</option>
        </select>
        <textarea
          className="field min-h-[60px] flex-1 font-mono text-xs"
          placeholder='{"result": 42}'
          value={ov.value}
          onChange={(e) => onChange(index, { ...ov, value: e.target.value })}
        />
      </div>
      <button className="btn-ghost mt-0.5" onClick={() => onRemove(index)} title="Remove override">
        <Trash2 className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Timeline item
// ---------------------------------------------------------------------------
function TimelineItem({ item }: { item: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  const name = item.name as string;
  const type = item.span_type as string;
  const status = item.status as string;
  const duration = item.duration_ms as number | null;
  const offset = item.offset_ms as number | null;
  const external = item.external as boolean;
  return (
    <div className="border-b border-line last:border-0">
      <button
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-raised"
        onClick={() => setOpen((o) => !o)}
      >
        {open ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" />}
        <StatusPill status={status} />
        <span className="flex-1 font-mono text-xs">{name}</span>
        <span className="text-[11px] text-muted">{type}</span>
        {external && <span className="rounded bg-warn/15 px-1.5 py-px text-[10px] text-warn">external</span>}
        {offset !== null && <span className="text-[11px] tabular-nums text-muted">+{fmtMs(offset)}</span>}
        {duration !== null && <span className="text-[11px] tabular-nums text-muted">{fmtMs(duration)}</span>}
      </button>
      {open && (
        <div className="bg-raised px-6 pb-3 pt-1 text-xs">
          <div className="mb-1 text-[11px] text-muted">span_id: <span className="font-mono">{String(item.span_id ?? "")}</span></div>
          {item.input_preview ? (
            <div className="mb-1"><span className="text-muted">input: </span>
              <span className="font-mono break-all">{String(item.input_preview)}</span></div>
          ) : null}
          {item.output_preview ? (
            <div className="mb-1"><span className="text-muted">output: </span>
              <span className="font-mono break-all">{String(item.output_preview)}</span></div>
          ) : null}
          {item.error_message ? (
            <div className="text-err">{String(item.error_type ?? "error")}: {String(item.error_message)}</div>
          ) : null}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Diff view
// ---------------------------------------------------------------------------
function DiffSpanRow({ s }: { s: import("../../types").SpanDiff }) {
  const [open, setOpen] = useState(false);
  const hasPayloadDiff = s.input_changed || s.output_changed;
  return (
    <div className={`border-b border-line last:border-0 ${s.override_applied ? "bg-accent/5" : ""}`}>
      <button
        type="button"
        className="flex w-full items-center gap-3 px-3 py-2 text-left text-xs hover:bg-raised"
        onClick={() => hasPayloadDiff && setOpen((o) => !o)}
      >
        {hasPayloadDiff ? (
          open ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" />
        ) : <span className="w-3.5 shrink-0" />}
        <StatusPill status={s.orig_status ?? "unknown"} />
        <span className="flex-1 font-mono">{s.name}</span>
        <span className="text-muted">{s.span_type}</span>
        {s.input_changed && <span className="rounded bg-accent/15 px-1.5 py-px text-[10px] text-accent">input changed</span>}
        {s.output_changed && <span className="rounded bg-accent/15 px-1.5 py-px text-[10px] text-accent">output changed</span>}
        {!s.override_applied && <span className="text-[10px] text-muted">unchanged</span>}
      </button>
      {open && hasPayloadDiff && (
        <div className="space-y-2 bg-raised px-6 py-2.5 text-xs">
          {s.input_diff && s.input_diff.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Input Diff</div>
              <pre className="max-h-56 overflow-auto rounded border border-line bg-bg p-2 font-mono text-[11px]">
                {s.input_diff.join("\n")}
              </pre>
            </div>
          )}
          {s.output_diff && s.output_diff.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Output Diff</div>
              <pre className="max-h-56 overflow-auto rounded border border-line bg-bg p-2 font-mono text-[11px]">
                {s.output_diff.join("\n")}
              </pre>
            </div>
          )}
          {s.output_changed && (
            <div className="grid gap-2 md:grid-cols-2">
              <div><div className="mb-1 text-[11px] text-muted">Original Output</div><Json value={s.orig_output} /></div>
              <div><div className="mb-1 text-[11px] text-muted">Branch Output</div><Json value={s.branch_output} /></div>
            </div>
          )}
          {s.input_changed && (
            <div className="grid gap-2 md:grid-cols-2">
              <div><div className="mb-1 text-[11px] text-muted">Original Input</div><Json value={s.orig_input} /></div>
              <div><div className="mb-1 text-[11px] text-muted">Branch Input</div><Json value={s.branch_input} /></div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function DiffView({ diff }: { diff: ReplayDiff }) {
  return (
    <div className="rounded-lg border border-line">
      <div className="border-b border-line px-3 py-2 text-xs font-medium text-muted uppercase tracking-wide">
        Span Diff ({diff.spans.length} spans)
      </div>
      {diff.spans.length === 0 ? (
        <div className="p-4 text-muted text-sm">No spans to compare.</div>
      ) : (
        <div>
          {diff.spans.map((s) => <DiffSpanRow key={s.source_span_id} s={s} />)}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Replay result panel
// ---------------------------------------------------------------------------
function ReplayResult({ replay }: { replay: ReplayOut }) {
  const diffQ = useQuery({
    queryKey: ["replay-diff", replay.id],
    queryFn: () => api.replayDiff(replay.id),
    enabled: replay.mode === "branch" && replay.status === "completed",
  });

  if (replay.status === "failed") {
    return (
      <div className="space-y-3">
        <SafetyBanner notice="Replay failed." />
        <div className="rounded-lg border border-err/40 bg-err/5 p-3 text-sm text-err">
          {replay.error_message ?? "Unknown error"}
        </div>
      </div>
    );
  }

  const result = replay.result ?? {};
  const notice = (result.safety_notice as string) ?? "";
  const warnings = (result.warnings as string[]) ?? [];
  const timeline = (result.timeline as Record<string, unknown>[]) ?? [];
  const srcTrace = result.source_trace as Record<string, unknown> | undefined;

  return (
    <div className="space-y-3">
      {notice && <SafetyBanner notice={notice} />}
      {warnings.map((w, i) => (
        <div key={i} className="rounded border border-warn/30 bg-warn/5 px-3 py-2 text-xs text-warn">{w}</div>
      ))}
      {srcTrace && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <span>
            Source: <Link className="font-mono text-accent hover:underline" to={`/traces/${replay.source_trace_id}`}>{srcTrace.name as string}</Link> · {srcTrace.status as string}
          </span>
          {replay.replay_trace_id && (
            <>
              <span>· Branch: <Link className="font-mono text-accent hover:underline" to={`/traces/${replay.replay_trace_id}`}>{shortId(replay.replay_trace_id)}</Link></span>
              <Link className="btn-ghost text-[11px]" to={`/compare?a=${encodeURIComponent(replay.source_trace_id)}&b=${encodeURIComponent(replay.replay_trace_id)}`}>
                <GitCompareArrows className="h-3 w-3" />Compare
              </Link>
            </>
          )}
        </div>
      )}
      {replay.mode === "playback" && timeline.length > 0 && (
        <Card title={`Timeline (${timeline.length} spans)`}>
          <div className="-mx-3 -mb-3">
            {timeline.map((item) => <TimelineItem key={item.span_id as string} item={item} />)}
          </div>
        </Card>
      )}
      {replay.mode === "branch" && (
        diffQ.isLoading ? <Loading /> :
        diffQ.error ? <ErrorState error={diffQ.error} retry={() => diffQ.refetch()} /> :
        diffQ.data ? <DiffView diff={diffQ.data} /> : null
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Session list
// ---------------------------------------------------------------------------
function SessionList({
  sessions, selected, onSelect,
}: {
  sessions: ReplayOut[]; selected: string | null; onSelect: (id: string) => void;
}) {
  if (sessions.length === 0) {
    return <Empty title="No replay sessions yet">Run a replay above to see results here.</Empty>;
  }
  return (
    <div className="rounded-lg border border-line">
      {sessions.map((s) => (
        <button
          key={s.id}
          className={`flex w-full items-center gap-3 border-b border-line px-3 py-2.5 text-left last:border-0 hover:bg-raised ${selected === s.id ? "bg-accent/10" : ""}`}
          onClick={() => onSelect(s.id)}
        >
          <StatusPill status={s.status} />
          <span className="rounded bg-panel px-1.5 py-px text-[11px] font-medium text-muted border border-line">{s.mode}</span>
          <span className="flex-1 font-mono text-xs text-muted">{shortId(s.id)}</span>
          <span className="text-[11px] text-muted">{fmtDate(s.created_at)}</span>
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------
export default function ReplayLab() {
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const location = useLocation();
  const [traceId, setTraceId] = useState(() => params.get("traceId") ?? "");
  const [mode, setMode] = useState<"playback" | "branch">(() =>
    params.get("mode") === "branch" || params.get("spanId") ? "branch" : "playback"
  );
  const [overrides, setOverrides] = useState<Override[]>(() => {
    const sid = params.get("spanId");
    if (!sid) return [];
    const prefill = (location.state as { prefillValue?: unknown } | null)?.prefillValue;
    return [{
      span_id: sid,
      override_type: params.get("overrideType") || "output",
      value: prefill !== undefined ? JSON.stringify(prefill, null, 2) : "{}",
    }];
  });
  const [selectedSession, setSelectedSession] = useState<string | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);

  useEffect(() => {
    const tid = params.get("traceId");
    const sid = params.get("spanId");
    if (tid) setTraceId(tid);
    if (sid) {
      setMode("branch");
      const prefill = (location.state as { prefillValue?: unknown } | null)?.prefillValue;
      setOverrides([{
        span_id: sid,
        override_type: params.get("overrideType") || "output",
        value: prefill !== undefined ? JSON.stringify(prefill, null, 2) : "{}",
      }]);
    }
  }, [params, location.state]);

  const recentTracesQ = useQuery({
    queryKey: ["traces", "replay-picker"],
    queryFn: () => api.traces("limit=50"),
  });
  const recentTraces: TraceRow[] = recentTracesQ.data?.items ?? [];

  const traceSpansQ = useQuery({
    queryKey: ["spans", traceId.trim()],
    queryFn: () => api.spans(traceId.trim()),
    enabled: mode === "branch" && traceId.trim().length > 0,
  });
  const traceSpans: SpanRow[] = traceSpansQ.data?.items ?? [];

  const sessionsQ = useQuery({
    queryKey: ["replays", traceId],
    queryFn: () => api.listReplays(traceId || undefined),
    enabled: true,
    refetchInterval: 0,
  });

  const selectedQ = useQuery({
    queryKey: ["replay", selectedSession],
    queryFn: () => api.getReplay(selectedSession!),
    enabled: !!selectedSession,
  });

  const runMut = useMutation({
    mutationFn: (body: Parameters<typeof api.createReplay>[0]) => api.createReplay(body),
    onSuccess: (data) => {
      qc.invalidateQueries({ queryKey: ["replays"] });
      setSelectedSession(data.id);
    },
  });

  function addOverride() {
    setOverrides((o) => [...o, { span_id: "", override_type: "output", value: "{}" }]);
  }
  function changeOverride(i: number, v: Override) {
    setOverrides((o) => o.map((x, idx) => idx === i ? v : x));
  }
  function removeOverride(i: number) {
    setOverrides((o) => o.filter((_, idx) => idx !== i));
  }

  function runReplay() {
    setParseError(null);
    if (!traceId.trim()) return;

    let parsedOverrides: Array<{ span_id: string; override_type: string; value: unknown }> = [];
    if (mode === "branch") {
      try {
        parsedOverrides = overrides.map((ov) => ({
          span_id: ov.span_id,
          override_type: ov.override_type,
          value: JSON.parse(ov.value || "null"),
        }));
      } catch (e) {
        setParseError(`Override value is not valid JSON: ${(e as Error).message}`);
        return;
      }
    }

    runMut.mutate({
      source_trace_id: traceId.trim(),
      mode,
      overrides: parsedOverrides,
    });
  }

  const sessions = (sessionsQ.data?.items ?? []) as ReplayOut[];
  const session = selectedSession ? (selectedQ.data as ReplayOut | undefined) : null;

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold">Replay Lab</h1>
        <p className="text-sm text-muted">Reconstruct execution timelines and explore counterfactual runs.</p>
      </div>

      {/* Configuration panel */}
      <Card title="Run a Replay">
        <div className="space-y-3">
          <div className="flex flex-wrap gap-3">
            <select
              aria-label="Pick trace"
              className="field min-w-[200px]"
              value={recentTraces.some((t) => t.id === traceId) ? traceId : ""}
              onChange={(e) => { setTraceId(e.target.value); setSelectedSession(null); }}
            >
              <option value="">Choose recent trace…</option>
              {recentTraces.map((t) => (
                <option key={t.id} value={t.id}>{t.name} ({t.status}) · {shortId(t.id)}</option>
              ))}
            </select>
            <input
              className="field min-w-[260px] flex-1 font-mono text-sm"
              placeholder="Trace ID"
              value={traceId}
              onChange={(e) => { setTraceId(e.target.value); setSelectedSession(null); }}
            />
            <select className="field" value={mode} onChange={(e) => setMode(e.target.value as "playback" | "branch")}>
              <option value="playback">Playback — read-only reconstruction</option>
              <option value="branch">Branch — apply overrides</option>
            </select>
          </div>

          {mode === "branch" && (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-muted uppercase tracking-wide">Span Overrides</span>
                <button className="btn-ghost text-xs" onClick={addOverride}>
                  <Plus className="h-3 w-3" />Add override
                </button>
              </div>
              {overrides.length === 0 && (
                <div className="rounded border border-dashed border-line py-3 text-center text-xs text-muted">
                  Add at least one override for branch replay.
                </div>
              )}
              {overrides.map((ov, i) => (
                <OverrideRow key={i} ov={ov} index={i} spans={traceSpans} onChange={changeOverride} onRemove={removeOverride} />
              ))}
            </div>
          )}

          {parseError && <div className="text-xs text-err">{parseError}</div>}
          {runMut.error && <div className="text-xs text-err">{(runMut.error as Error).message}</div>}

          <button
            className="btn flex items-center gap-1.5"
            disabled={!traceId.trim() || runMut.isPending}
            onClick={runReplay}
          >
            <Play className="h-3.5 w-3.5" />
            {runMut.isPending ? "Running…" : "Run Replay"}
          </button>
        </div>
      </Card>

      <div className="grid gap-4 lg:grid-cols-[280px_1fr]">
        {/* Session list */}
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-muted uppercase tracking-wide">Sessions</span>
            {traceId && (
              <span className="font-mono text-[11px] text-muted">{shortId(traceId)}</span>
            )}
          </div>
          {sessionsQ.isLoading ? <Loading /> :
           sessionsQ.error ? <ErrorState error={sessionsQ.error} retry={() => sessionsQ.refetch()} /> :
           <SessionList sessions={sessions} selected={selectedSession} onSelect={setSelectedSession} />}
        </div>

        {/* Result panel */}
        <div>
          {!selectedSession && (
            <div className="flex h-full items-center justify-center rounded-lg border border-dashed border-line py-16 text-muted">
              <div className="text-center">
                <GitFork className="mx-auto mb-2 h-8 w-8 opacity-30" />
                <div className="text-sm">Select a session to view results</div>
              </div>
            </div>
          )}
          {selectedSession && selectedQ.isLoading && <Loading />}
          {selectedSession && selectedQ.error && <ErrorState error={selectedQ.error} retry={() => selectedQ.refetch()} />}
          {session && <ReplayResult replay={session} />}
        </div>
      </div>
    </div>
  );
}
