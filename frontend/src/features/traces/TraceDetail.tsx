import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Download, GanttChart, GitBranch } from "lucide-react";
import { api } from "../../lib/api";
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

  if (trace.isLoading) return <Loading label="Loading trace..." />;
  if (trace.error) return <ErrorState error={trace.error} retry={() => trace.refetch()} />;
  const t = trace.data!;
  const toggle = (id: string) => setCollapsed((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  return (
    <div className="flex h-full flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <Link className="btn" to="/traces"><ArrowLeft className="h-3.5 w-3.5" />Traces</Link>
        <h1 className="text-base font-semibold">{t.name}</h1><StatusPill status={t.status} />
        <span className="text-muted">{fmtDate(t.started_at)} · {fmtMs(t.duration_ms)} · {t.span_count} spans · {t.error_count} errors
          {t.total_tokens != null && ` · ${fmtInt(t.total_tokens)} tokens`}{t.cost_usd != null && ` · ${fmtUsd(t.cost_usd)}`}</span>
        <span className="ml-auto flex items-center gap-1"><CopyButton text={t.id} label="Trace ID" />
          <a className="btn" href={api.exportUrl(t.id)} download><Download className="h-3.5 w-3.5" />Export</a></span>
      </div>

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
