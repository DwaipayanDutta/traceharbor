import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle, ArrowLeft, Clock, Download, FileCode2, FileText,
  GanttChart, GitBranch, GitCompareArrows, GitFork, Repeat, Zap,
} from "lucide-react";
import { api } from "../../lib/api";
import { analyzeTraceSpans } from "../../lib/diagnostics";
import { fmtDate, fmtInt, fmtMs, fmtUsd } from "../../lib/format";
import { CopyButton, ErrorState, Loading, StatusPill } from "../../components/ui";
import SpanTree, { buildRows } from "./SpanTree";
const GraphView = lazy(() => import("./GraphView")); // React Flow is only loaded for the graph view
import TimelineView from "./TimelineView";
import SpanPanel from "./SpanPanel";

export default function TraceDetail({ initialView = "graph" }: { initialView?: "graph" | "timeline" }) {
  const { traceId = "" } = useParams();
  const nav = useNavigate();
  const [view, setView] = useState<"graph" | "timeline">(initialView);
  const [selected, setSelected] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());

  const trace = useQuery({ queryKey: ["trace", traceId], queryFn: () => api.trace(traceId) });
  const spans = useQuery({ queryKey: ["spans", traceId], queryFn: () => api.spans(traceId) });
  const graph = useQuery({ queryKey: ["graph", traceId], queryFn: () => api.graph(traceId) });
  const timeline = useQuery({ queryKey: ["timeline", traceId], queryFn: () => api.timeline(traceId), enabled: view === "timeline" });

  const rows = useMemo(() => buildRows(spans.data?.items ?? [], collapsed, search), [spans.data, collapsed, search]);
  const slowMs = useMemo(() => {
    const d = (spans.data?.items ?? []).map((s) => s.duration_ms ?? 0).filter((x) => x > 0).sort((a, b) => a - b);
    return d.length >= 5 ? d[Math.floor(d.length * 0.9)] : 0; // top decile of this trace's own spans
  }, [spans.data]);

  // Default selection: the origin of a failure (a failed span with no failed child), else the first span.
  useEffect(() => {
    const items = spans.data?.items;
    if (!selected && items?.length) {
      const failedParents = new Set(items.filter((s) => s.status === "error" && s.parent_span_id).map((s) => s.parent_span_id));
      const origin = items.find((s) => s.status === "error" && !failedParents.has(s.id));
      setSelected((origin ?? items[0]).id);
    }
  }, [spans.data, selected]);
  useEffect(() => { setSelected(null); setSearch(""); setCollapsed(new Set()); }, [traceId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || e.metaKey || e.ctrlKey) return;
      if (e.key === "Escape") nav("/traces");
      if (e.key === "j" || e.key === "k" || e.key === "ArrowDown" || e.key === "ArrowUp") {
        const i = rows.findIndex((r) => r.span.id === selected);
        const next = rows[Math.min(rows.length - 1, Math.max(0, i + (e.key === "j" || e.key === "ArrowDown" ? 1 : -1)))];
        if (next) { e.preventDefault(); setSelected(next.span.id); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rows, selected, nav]);

  const diag = useMemo(
    () => (trace.data && spans.data?.items?.length ? analyzeTraceSpans(trace.data, spans.data.items) : null),
    [trace.data, spans.data],
  );

  if (trace.isLoading) return <Loading label="Loading trace..." />;
  if (trace.error) return <ErrorState error={trace.error} retry={() => trace.refetch()} />;
  const t = trace.data!;
  const toggle = (id: string) => setCollapsed((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Link className="btn" to="/traces"><ArrowLeft className="h-3.5 w-3.5" />Traces</Link>
        <h1 className="text-base font-semibold">{t.name}</h1><StatusPill status={t.status} />
        <span className="text-muted">{fmtDate(t.started_at)} · {fmtMs(t.duration_ms)} · {t.span_count} spans · {t.error_count} errors
          {t.total_tokens != null && ` · ${fmtInt(t.total_tokens)} tokens`}{t.cost_usd != null && ` · ${fmtUsd(t.cost_usd)}`}</span>
        <span className="ml-auto flex flex-wrap items-center gap-1">
          <CopyButton text={t.id} label="Trace ID" />
          <Link className="btn" to={`/replay?traceId=${encodeURIComponent(t.id)}`}><GitFork className="h-3.5 w-3.5" />Replay</Link>
          <Link className="btn" to={`/compare?a=${encodeURIComponent(t.id)}`}><GitCompareArrows className="h-3.5 w-3.5" />Compare</Link>
          <a className="btn" href={api.exportUrl(t.id)} download><Download className="h-3.5 w-3.5" />Export</a>
          <a className="btn" href={api.exportUrl(t.id, "markdown")} download title="Export Markdown report"><FileText className="h-3.5 w-3.5" />MD</a>
          <a className="btn" href={api.exportUrl(t.id, "pytest")} download title="Export pytest regression fixture"><FileCode2 className="h-3.5 w-3.5" />pytest</a>
        </span>
      </div>

      {diag && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-panel px-3 py-2 text-xs" data-testid="trace-diagnostics">
          <div className="flex items-center gap-2">
            <span className="font-medium uppercase tracking-wide text-[11px] text-muted">Time split</span>
            <div className="flex h-2 w-28 overflow-hidden rounded-full bg-raised" title={`LLM ${diag.time_breakdown.llm_pct}% · Tools ${diag.time_breakdown.tool_pct}% · Retriever ${diag.time_breakdown.retriever_pct}% · Other ${(diag.time_breakdown.orchestration_pct + diag.time_breakdown.other_pct).toFixed(1)}%`}>
              {diag.time_breakdown.llm_pct > 0 && <div className="bg-accent" style={{ width: `${diag.time_breakdown.llm_pct}%` }} />}
              {diag.time_breakdown.tool_pct > 0 && <div className="bg-ok" style={{ width: `${diag.time_breakdown.tool_pct}%` }} />}
              {diag.time_breakdown.retriever_pct > 0 && <div className="bg-warn" style={{ width: `${diag.time_breakdown.retriever_pct}%` }} />}
              <div className="flex-1 bg-muted/30" />
            </div>
            <span className="text-muted">
              LLM {diag.time_breakdown.llm_pct}% · Tool {diag.time_breakdown.tool_pct}%
              {diag.time_breakdown.retriever_pct > 0 ? ` · Retr ${diag.time_breakdown.retriever_pct}%` : ""}
            </span>
          </div>

          {diag.slowest_span && (
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded border border-line bg-raised px-2 py-0.5 hover:border-accent"
              onClick={() => setSelected(diag.slowest_span!.span_id)}
              title="Jump to slowest step"
            >
              <Clock className="h-3 w-3 text-warn" />
              <span>Slowest: <strong className="font-medium">{diag.slowest_span.name}</strong> ({fmtMs(diag.slowest_span.duration_ms)})</span>
            </button>
          )}

          {diag.top_token_span && (
            <button
              type="button"
              className="inline-flex items-center gap-1 rounded border border-line bg-raised px-2 py-0.5 hover:border-accent"
              onClick={() => setSelected(diag.top_token_span!.span_id)}
              title="Jump to highest-token span"
            >
              <Zap className="h-3 w-3 text-accent" />
              <span>Top tokens: <strong className="font-medium">{diag.top_token_span.name}</strong> ({fmtInt(diag.top_token_span.total_tokens)})</span>
            </button>
          )}

          {diag.loops.map((lp) => (
            <button
              key={`${lp.span_type}:${lp.name}`}
              type="button"
              className="inline-flex items-center gap-1 rounded border border-warn/40 bg-warn/10 px-2 py-0.5 text-warn hover:border-warn"
              onClick={() => lp.span_ids[0] && setSelected(lp.span_ids[0])}
            >
              <Repeat className="h-3 w-3" />
              <span>Loop? {lp.name} ×{lp.count}</span>
            </button>
          ))}

          {diag.failure_origin && (
            <button
              type="button"
              className="ml-auto inline-flex items-center gap-1 rounded border border-err/40 bg-err/10 px-2 py-0.5 text-err hover:border-err"
              onClick={() => setSelected(diag.failure_origin!.span_id)}
            >
              <AlertTriangle className="h-3 w-3" />
              <span>Origin: {diag.failure_origin.name}</span>
            </button>
          )}
        </div>
      )}

      {spans.isLoading && <Loading label="Loading spans..." />}
      {spans.error && <ErrorState error={spans.error} retry={() => spans.refetch()} />}
      {spans.data && spans.data.items.length === 0 && <div className="rounded-lg border border-dashed border-line py-10 text-center text-muted">This trace has no spans yet{t.status === "running" ? " (still running)" : ""}.</div>}
      {spans.data && spans.data.items.length > 0 && (
        <div className="grid min-h-0 flex-1 gap-3 xl:grid-cols-[300px_minmax(0,1fr)_380px]" style={{ minHeight: 480 }}>
          <div className="flex min-h-[260px] flex-col rounded-lg border border-line bg-panel">
            <div className="border-b border-line p-2"><input data-search aria-label="Search spans" className="field w-full" placeholder="Search spans  ( / )" value={search} onChange={(e) => setSearch(e.target.value)} /></div>
            <div className="min-h-0 flex-1 p-1"><SpanTree rows={rows} selected={selected} onSelect={setSelected} onToggle={toggle} slowMs={slowMs} /></div>
          </div>
          <div className="flex min-h-[380px] flex-col rounded-lg border border-line bg-panel">
            <div className="flex items-center gap-1 border-b border-line p-1.5" role="tablist">
              <button role="tab" aria-selected={view === "graph"} className={`btn ${view === "graph" ? "!border-accent text-accent" : ""}`} onClick={() => setView("graph")}><GitBranch className="h-3.5 w-3.5" />Graph</button>
              <button role="tab" aria-selected={view === "timeline"} className={`btn ${view === "timeline" ? "!border-accent text-accent" : ""}`} onClick={() => setView("timeline")}><GanttChart className="h-3.5 w-3.5" />Timeline</button>
              {graph.data && graph.data.orphan_span_ids.length > 0 && <span className="ml-2 text-[11px] text-warn">{graph.data.orphan_span_ids.length} span(s) reference a parent that was never recorded</span>}
            </div>
            <div className="min-h-0 flex-1">
              {view === "graph" && (graph.isLoading ? <Loading /> : graph.error ? <ErrorState error={graph.error} /> :
                graph.data && <Suspense fallback={<Loading label="Loading graph..." />}><GraphView graph={graph.data} selected={selected} onSelect={setSelected} search={search} slowMs={slowMs} traceId={traceId} /></Suspense>)}
              {view === "timeline" && (timeline.isLoading ? <Loading /> : timeline.error ? <ErrorState error={timeline.error} /> :
                timeline.data && <TimelineView timeline={timeline.data} selected={selected} onSelect={setSelected} search={search} />)}
            </div>
          </div>
          <div className="min-h-[300px] rounded-lg border border-line bg-panel"><SpanPanel traceId={traceId} spanId={selected} /></div>
        </div>
      )}
    </div>
  );
}
