import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Download, GitCompareArrows, Trash2 } from "lucide-react";
import { api, qs } from "../../lib/api";
import { fmtDate, fmtInt, fmtMs, shortId } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { CopyButton, Empty, ErrorState, Loading, SNIPPET, StatusPill } from "../../components/ui";

const SIZES = [25, 50, 100];
type Sort = "started_at" | "duration_ms" | "name" | "status" | "span_count" | "error_count" | "total_tokens";

export default function TraceList() {
  const nav = useNavigate();
  const qc = useQueryClient();
  const scope = useScope();
  const [f, setF] = useState({ q: "", status: "", agent: "", model: "", tool: "", tag: "", hasError: "", minMs: "", maxMs: "" });
  const [sort, setSort] = useState<Sort>("started_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState(25);
  const [compareIds, setCompareIds] = useState<string[]>([]);
  const patch = (p: Partial<typeof f>) => { setF((o) => ({ ...o, ...p })); setOffset(0); };
  const toggleCompare = (id: string) =>
    setCompareIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length >= 2 ? [prev[1], id] : [...prev, id],
    );

  const facets = useQuery({ queryKey: ["facets", scope.project], queryFn: () => api.facets(scope.project || undefined) });
  const query = useMemo(() => qs({
    project: scope.project, environment: scope.environment, started_after: scope.startedAfter(),
    q: f.q, status: f.status, agent: f.agent, model: f.model, tool: f.tool, tag: f.tag, has_error: f.hasError,
    min_duration_ms: f.minMs, max_duration_ms: f.maxMs, sort, order, limit, offset,
  }), [scope, f, sort, order, limit, offset]);
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ["traces", query], queryFn: () => api.traces(query) });
  const del = useMutation({ mutationFn: api.deleteTrace, onSuccess: () => qc.invalidateQueries() });

  const th = (label: string, key?: Sort) => (
    <th className="th" aria-sort={key && sort === key ? (order === "asc" ? "ascending" : "descending") : undefined}>
      {key ? (
        <button className="inline-flex items-center gap-1 uppercase" onClick={() => { if (sort === key) setOrder(order === "asc" ? "desc" : "asc"); else { setSort(key); setOrder("desc"); } }}>
          {label}{sort === key && (order === "asc" ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
        </button>
      ) : label}
    </th>
  );
  const sel = (label: string, key: keyof typeof f, opts: string[]) => (
    <select aria-label={label} className="field" value={f[key]} onChange={(e) => patch({ [key]: e.target.value })}>
      <option value="">{label}</option>{opts.map((o) => <option key={o}>{o}</option>)}
    </select>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-base font-semibold">Traces</h1><ScopeBar /></div>
      <div className="flex flex-wrap items-center gap-2">
        <input data-search aria-label="Search traces" className="field w-64" placeholder="Search name or trace ID  ( / )" value={f.q} onChange={(e) => patch({ q: e.target.value })} />
        {sel("Status", "status", ["ok", "error", "running", "cancelled"])}
        {sel("Agent", "agent", facets.data?.agents ?? [])}
        {sel("Model", "model", facets.data?.models ?? [])}
        {sel("Tool", "tool", facets.data?.tools ?? [])}
        {sel("Tag", "tag", facets.data?.tags ?? [])}
        <select aria-label="Errors" className="field" value={f.hasError} onChange={(e) => patch({ hasError: e.target.value })}>
          <option value="">Errors: any</option><option value="true">With errors</option><option value="false">Without errors</option>
        </select>
        <input aria-label="Min latency ms" className="field w-28" type="number" min={0} placeholder="min ms" value={f.minMs} onChange={(e) => patch({ minMs: e.target.value })} />
        <input aria-label="Max latency ms" className="field w-28" type="number" min={0} placeholder="max ms" value={f.maxMs} onChange={(e) => patch({ maxMs: e.target.value })} />
        <button className="btn" onClick={() => { setF({ q: "", status: "", agent: "", model: "", tool: "", tag: "", hasError: "", minMs: "", maxMs: "" }); setOffset(0); }}>Clear</button>
        {compareIds.length === 2 && (
          <button
            className="btn !border-accent text-accent"
            onClick={() => nav(`/compare?a=${encodeURIComponent(compareIds[0])}&b=${encodeURIComponent(compareIds[1])}`)}
          >
            <GitCompareArrows className="h-3.5 w-3.5" />Compare selected (2)
          </button>
        )}
        <span className="ml-auto text-muted">{data ? `${fmtInt(data.total)} traces` : ""}</span>
      </div>

      {isLoading && <Loading label="Loading traces..." />}
      {error && <ErrorState error={error} retry={() => refetch()} />}
      {data && data.total === 0 && (
        <Empty title="No traces found">
          {Object.values(f).some(Boolean) ? "Try clearing the filters." : <>Instrument an agent:<pre className="mx-auto mt-3 w-fit rounded-md border border-line bg-bg p-3 text-left font-mono text-[12px]">{SNIPPET}</pre></>}
        </Empty>
      )}
      {data && data.items.length > 0 && (
        <div className="overflow-x-auto rounded-lg border border-line bg-panel">
          <table className="w-full">
            <thead className="border-b border-line"><tr>
              {th("")}{th("Trace ID")}{th("Name", "name")}{th("Project")}{th("Status", "status")}{th("Started", "started_at")}{th("Duration", "duration_ms")}
              {th("Spans", "span_count")}{th("Errors", "error_count")}{th("Tokens", "total_tokens")}{th("")}
            </tr></thead>
            <tbody>
              {data.items.map((t) => (
                <tr key={t.id} className="cursor-pointer border-b border-line last:border-0 hover:bg-raised" onClick={() => nav(`/traces/${t.id}`)}>
                  <td className="td w-6 pr-0" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={`Select ${t.name} for comparison`}
                      checked={compareIds.includes(t.id)}
                      onChange={() => toggleCompare(t.id)}
                    />
                  </td>
                  <td className="td font-mono text-[12px] text-muted" title={t.id}>{shortId(t.id)}</td>
                  <td className="td font-medium">{t.name}{t.tags.length > 0 && <span className="ml-2 text-[11px] text-muted">{t.tags.join(", ")}</span>}</td>
                  <td className="td text-muted">{t.project}{t.environment ? ` / ${t.environment}` : ""}</td>
                  <td className="td"><StatusPill status={t.status} /></td>
                  <td className="td whitespace-nowrap">{fmtDate(t.started_at)}</td>
                  <td className="td tabular-nums">{fmtMs(t.duration_ms)}</td>
                  <td className="td tabular-nums">{t.span_count}</td>
                  <td className={`td tabular-nums ${t.error_count ? "text-err" : "text-muted"}`}>{t.error_count || "-"}</td>
                  <td className="td tabular-nums">{fmtInt(t.total_tokens)}</td>
                  <td className="td whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                    <CopyButton text={t.id} label="ID" />
                    <a className="btn-ghost" href={api.exportUrl(t.id)} download title="Export sanitized bundle"><Download className="h-3.5 w-3.5" />Export</a>
                    <button className="btn-ghost hover:!text-err" onClick={() => window.confirm(`Delete trace "${t.name}" and its data?`) && del.mutate(t.id)}><Trash2 className="h-3.5 w-3.5" />Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && data.total > 0 && (
        <div className="flex items-center gap-2">
          <button className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button>
          <button className="btn" disabled={offset + limit >= data.total} onClick={() => setOffset(offset + limit)}>Next</button>
          <span className="text-muted">{offset + 1}-{Math.min(offset + limit, data.total)} of {data.total}</span>
          <select aria-label="Page size" className="field ml-auto" value={limit} onChange={(e) => { setLimit(Number(e.target.value)); setOffset(0); }}>
            {SIZES.map((s) => <option key={s} value={s}>{s} / page</option>)}
          </select>
        </div>
      )}
    </div>
  );
}
