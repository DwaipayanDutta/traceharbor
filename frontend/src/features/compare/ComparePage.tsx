import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, ChevronDown, ChevronRight, GitCompareArrows } from "lucide-react";
import { api, qs } from "../../lib/api";
import { fmtDate, fmtInt, fmtMs, fmtUsd, shortId } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { Card, Empty, ErrorState, Json, Loading, Stat, StatusPill } from "../../components/ui";
import type { SpanComparisonRow, TraceRow } from "../../types";

function signedMs(v: number | null | undefined): string {
  if (v == null) return "-";
  const sign = v > 0 ? "+" : v < 0 ? "-" : "";
  return `${sign}${fmtMs(Math.abs(v))}`;
}

function signedInt(v: number | null | undefined): string {
  if (v == null) return "-";
  return `${v > 0 ? "+" : ""}${v.toLocaleString()}`;
}

function DiffLines({ lines }: { lines: string[] }) {
  if (!lines.length) return <div className="text-xs text-muted">No diff lines.</div>;
  return (
    <pre className="max-h-72 overflow-auto rounded-md border border-line bg-bg p-2 font-mono text-[11px] leading-relaxed">
      {lines.map((line, i) => {
        const cls = line.startsWith("+") && !line.startsWith("+++")
          ? "text-ok"
          : line.startsWith("-") && !line.startsWith("---")
          ? "text-err"
          : line.startsWith("@@")
          ? "text-accent"
          : "text-muted";
        return <div key={i} className={cls}>{line}</div>;
      })}
    </pre>
  );
}

function ComparisonRow({ row }: { row: SpanComparisonRow }) {
  const [open, setOpen] = useState(false);
  const changed = row.match_type !== "matched" || row.status_changed || row.input_changed || row.output_changed || row.error_changed;

  return (
    <div className={`border-b border-line last:border-0 ${changed ? "bg-accent/5" : ""}`}>
      <button
        type="button"
        className="flex w-full flex-wrap items-center gap-2 px-3 py-2 text-left text-xs hover:bg-raised"
        onClick={() => setOpen((o) => !o)}
      >
        {open ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" />}
        <span className="font-mono font-medium">{row.name}</span>
        <span className="text-muted">{row.span_type}</span>
        {row.match_type === "only_a" && <span className="rounded bg-err/15 px-1.5 py-px text-[10px] text-err">only in A</span>}
        {row.match_type === "only_b" && <span className="rounded bg-ok/15 px-1.5 py-px text-[10px] text-ok">only in B</span>}
        {row.status_changed && <span className="rounded bg-warn/15 px-1.5 py-px text-[10px] text-warn">status: {row.span_a?.status} → {row.span_b?.status}</span>}
        {row.input_changed && <span className="rounded bg-accent/15 px-1.5 py-px text-[10px] text-accent">input changed</span>}
        {row.output_changed && <span className="rounded bg-accent/15 px-1.5 py-px text-[10px] text-accent">output changed</span>}
        {row.error_changed && <span className="rounded bg-err/15 px-1.5 py-px text-[10px] text-err">error changed</span>}
        {!changed && <span className="text-[10px] text-muted">identical</span>}
        <span className="ml-auto flex items-center gap-2 tabular-nums text-muted">
          <span>A: {fmtMs(row.span_a?.duration_ms)}</span>
          <span>B: {fmtMs(row.span_b?.duration_ms)}</span>
          {row.duration_delta_ms != null && (
            <span className={row.duration_delta_ms > 0 ? "text-warn" : row.duration_delta_ms < 0 ? "text-ok" : ""}>
              ({signedMs(row.duration_delta_ms)})
            </span>
          )}
        </span>
      </button>

      {open && (
        <div className="space-y-3 bg-raised px-6 py-3 text-xs">
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Trace A ({row.span_a ? shortId(row.span_a.id) : "absent"})</div>
              {row.span_a ? <StatusPill status={row.span_a.status} /> : <span className="text-muted">-</span>}
              {row.span_a?.error_message && <div className="mt-1 text-err">{row.span_a.error_type}: {row.span_a.error_message}</div>}
            </div>
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Trace B ({row.span_b ? shortId(row.span_b.id) : "absent"})</div>
              {row.span_b ? <StatusPill status={row.span_b.status} /> : <span className="text-muted">-</span>}
              {row.span_b?.error_message && <div className="mt-1 text-err">{row.span_b.error_type}: {row.span_b.error_message}</div>}
            </div>
          </div>

          {row.input_diff.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Input Diff</div>
              <DiffLines lines={row.input_diff} />
            </div>
          )}
          {row.output_diff.length > 0 && (
            <div>
              <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">Output Diff</div>
              <DiffLines lines={row.output_diff} />
            </div>
          )}

          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <div className="mb-1 text-[11px] text-muted">A Output</div>
              <Json value={row.a_output} />
            </div>
            <div>
              <div className="mb-1 text-[11px] text-muted">B Output</div>
              <Json value={row.b_output} />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function ComparePage() {
  const [params, setParams] = useSearchParams();
  const scope = useScope();
  const [traceA, setTraceA] = useState(params.get("a") ?? "");
  const [traceB, setTraceB] = useState(params.get("b") ?? "");
  const [onlyChanged, setOnlyChanged] = useState(false);

  useEffect(() => {
    const a = params.get("a");
    const b = params.get("b");
    if (a != null && a !== traceA) setTraceA(a);
    if (b != null && b !== traceB) setTraceB(b);
  }, [params]); // eslint-disable-line react-hooks/exhaustive-deps

  const listQuery = qs({ project: scope.project, environment: scope.environment, started_after: scope.startedAfter(), limit: 50 });
  const tracesQ = useQuery({ queryKey: ["traces", "compare-picker", listQuery], queryFn: () => api.traces(listQuery) });
  const recentTraces: TraceRow[] = tracesQ.data?.items ?? [];

  const canCompare = traceA.trim().length > 0 && traceB.trim().length > 0;
  const cmpQ = useQuery({
    queryKey: ["compare", traceA.trim(), traceB.trim()],
    queryFn: () => api.compareTraces(traceA.trim(), traceB.trim()),
    enabled: canCompare,
  });

  const updateIds = (a: string, b: string) => {
    setTraceA(a);
    setTraceB(b);
    const next = new URLSearchParams();
    if (a.trim()) next.set("a", a.trim());
    if (b.trim()) next.set("b", b.trim());
    setParams(next, { replace: true });
  };

  const d = cmpQ.data;
  const spans = (d?.spans ?? []).filter((s) =>
    !onlyChanged || s.match_type !== "matched" || s.status_changed || s.input_changed || s.output_changed || s.error_changed
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 className="text-lg font-semibold">Trace Comparison</h1>
          <p className="text-sm text-muted">Compare two executions side by side—latencies, tokens, errors, and payload diffs.</p>
        </div>
        <ScopeBar />
      </div>

      <Card title="Select Traces">
        <div className="grid gap-3 md:grid-cols-[1fr_auto_1fr] md:items-end">
          <div className="space-y-1.5">
            <label className="block text-xs text-muted">Baseline (Trace A)</label>
            <select aria-label="Pick Trace A" className="field w-full" value={recentTraces.some((t) => t.id === traceA) ? traceA : ""} onChange={(e) => updateIds(e.target.value, traceB)}>
              <option value="">Choose recent trace…</option>
              {recentTraces.map((t) => (
                <option key={t.id} value={t.id}>{t.name} ({t.status} · {fmtMs(t.duration_ms)}) · {shortId(t.id)}</option>
              ))}
            </select>
            <input aria-label="Trace A ID" className="field w-full font-mono text-xs" placeholder="Trace A ID" value={traceA} onChange={(e) => updateIds(e.target.value, traceB)} />
          </div>

          <button
            type="button"
            className="btn justify-center"
            onClick={() => updateIds(traceB, traceA)}
            title="Swap A and B"
            aria-label="Swap traces"
          >
            <ArrowLeftRight className="h-3.5 w-3.5" />
          </button>

          <div className="space-y-1.5">
            <label className="block text-xs text-muted">Comparison (Trace B)</label>
            <select aria-label="Pick Trace B" className="field w-full" value={recentTraces.some((t) => t.id === traceB) ? traceB : ""} onChange={(e) => updateIds(traceA, e.target.value)}>
              <option value="">Choose recent trace…</option>
              {recentTraces.map((t) => (
                <option key={t.id} value={t.id}>{t.name} ({t.status} · {fmtMs(t.duration_ms)}) · {shortId(t.id)}</option>
              ))}
            </select>
            <input aria-label="Trace B ID" className="field w-full font-mono text-xs" placeholder="Trace B ID" value={traceB} onChange={(e) => updateIds(traceA, e.target.value)} />
          </div>
        </div>
      </Card>

      {!canCompare && (
        <Empty title="Select two traces to compare">
          <GitCompareArrows className="mx-auto mb-2 h-6 w-6 text-muted" />
          Pick a baseline trace and a comparison trace above.
        </Empty>
      )}
      {canCompare && cmpQ.isLoading && <Loading label="Comparing traces..." />}
      {canCompare && cmpQ.error && <ErrorState error={cmpQ.error} retry={() => cmpQ.refetch()} />}

      {d && (
        <>
          <div className="grid gap-3 md:grid-cols-2">
            {[
              { label: "Trace A (Baseline)", t: d.trace_a },
              { label: "Trace B (Comparison)", t: d.trace_b },
            ].map(({ label, t }) => (
              <div key={label} className="rounded-lg border border-line bg-panel p-3 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] uppercase tracking-wide text-muted">{label}</span>
                  <StatusPill status={t.status} />
                </div>
                <Link className="mt-1 block font-medium text-sm hover:text-accent" to={`/traces/${t.id}`}>{t.name}</Link>
                <div className="mt-1 text-muted">
                  {fmtDate(t.started_at)} · {fmtMs(t.duration_ms)} · {t.span_count} spans · {t.error_count} errors
                  {t.total_tokens != null ? ` · ${fmtInt(t.total_tokens)} tokens` : ""}
                  {t.cost_usd != null ? ` · ${fmtUsd(t.cost_usd)}` : ""}
                </div>
              </div>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
            <Stat
              label="Duration delta"
              value={signedMs(d.summary.duration_delta_ms)}
              tone={d.summary.duration_delta_ms != null ? (d.summary.duration_delta_ms > 0 ? "err" : d.summary.duration_delta_ms < 0 ? "ok" : undefined) : undefined}
            />
            <Stat label="Span delta" value={signedInt(d.summary.span_count_delta)} />
            <Stat
              label="Error delta"
              value={signedInt(d.summary.error_count_delta)}
              tone={d.summary.error_count_delta > 0 ? "err" : d.summary.error_count_delta < 0 ? "ok" : undefined}
            />
            <Stat label="Token delta" value={signedInt(d.summary.token_delta)} />
            <Stat label="Changed spans" value={fmtInt(d.summary.changed_spans)} sub={`${d.summary.matched_spans} matched`} />
          </div>

          <Card
            title={`Span Alignment (${spans.length})`}
            right={
              <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted">
                <input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} />
                Changed / unmatched only
              </label>
            }
          >
            {spans.length === 0 ? (
              <div className="py-4 text-center text-muted">No differing spans found.</div>
            ) : (
              <div className="-mx-3 -mb-3">
                {spans.map((row, idx) => (
                  <ComparisonRow key={`${row.span_a?.id ?? "na"}:${row.span_b?.id ?? "nb"}:${idx}`} row={row} />
                ))}
              </div>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
