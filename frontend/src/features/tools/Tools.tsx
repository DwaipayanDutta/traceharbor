import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { fmtDate, fmtMs, fmtPct } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { Card, Empty, ErrorState, Json, Loading, StatusPill } from "../../components/ui";

function ToolDetailPanel({ name, q }: { name: string; q: string }) {
  const { data: d, error, isLoading } = useQuery({ queryKey: ["tool", name, q], queryFn: () => api.toolDetail(name, q) });
  if (isLoading) return <Loading />;
  if (error) return <ErrorState error={error} />;
  if (!d) return null;
  return (
    <div className="space-y-3">
      <Card title="Observed input schema"><div className="mb-2 text-[11px] text-muted">{d.schema_note}</div>
        {Object.keys(d.observed_input_schema).length === 0 ? <div className="text-muted">No structured inputs recorded.</div> : (
          <table className="w-full"><tbody>{Object.entries(d.observed_input_schema).map(([k, t]) => (
            <tr key={k} className="border-t border-line first:border-0"><td className="py-1 font-mono text-[12px]">{k}</td><td className="py-1 text-muted">{t.join(" | ")}</td></tr>))}</tbody></table>)}
      </Card>
      <Card title="Last output"><Json value={d.last_output} /></Card>
      <Card title={`Error history (${d.error_history.length})`}>
        {d.error_history.length === 0 ? <div className="text-muted">No failures recorded.</div> : (
          <ul className="space-y-1.5">{d.error_history.map((e) => (
            <li key={e.span_id}><Link className="text-err hover:underline" to={`/traces/${e.trace_id}`}>{e.error_type ?? "Error"}</Link>
              <span className="text-muted"> {e.error_message} · {fmtDate(e.started_at)}</span></li>))}</ul>)}
      </Card>
      <Card title="Recent invocations">
        <table className="w-full"><tbody>{d.recent_invocations.slice(0, 15).map((i) => (
          <tr key={i.span_id} className="border-t border-line first:border-0">
            <td className="py-1"><Link className="hover:text-accent" to={`/traces/${i.trace_id}`}>{fmtDate(i.started_at)}</Link></td>
            <td className="py-1"><StatusPill status={i.status} /></td><td className="py-1 text-right tabular-nums">{fmtMs(i.duration_ms)}</td></tr>))}</tbody></table>
        <div className="mt-2 text-[11px] text-muted">{d.trace_ids.length} associated trace(s)</div>
      </Card>
    </div>
  );
}

export default function Tools() {
  const scope = useScope();
  const q = scope.query();
  const [sel, setSel] = useState<string | null>(null);
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ["tools", q], queryFn: () => api.tools(q) });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-base font-semibold">Tool Inspector</h1><ScopeBar /></div>
      {isLoading && <Loading />}
      {error && <ErrorState error={error} retry={() => refetch()} />}
      {data && data.items.length === 0 && <Empty title="No tool calls recorded">Spans with <code>span_type="tool"</code> or a <code>tool.name</code> attribute appear here.</Empty>}
      {data && data.items.length > 0 && (
        <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <div className="overflow-x-auto rounded-lg border border-line bg-panel">
            <table className="w-full">
              <thead className="border-b border-line"><tr><th className="th">Tool</th><th className="th">Calls</th><th className="th">Success</th><th className="th">Avg</th><th className="th">Max</th><th className="th">Last used</th></tr></thead>
              <tbody>{data.items.map((t) => (
                <tr key={t.name} onClick={() => setSel(t.name)} className={`cursor-pointer border-b border-line last:border-0 hover:bg-raised ${sel === t.name ? "bg-accent/10" : ""}`}>
                  <td className="td font-medium">{t.name}</td><td className="td tabular-nums">{t.invocations}</td>
                  <td className={`td tabular-nums ${t.errors ? "text-err" : ""}`}>{fmtPct(t.success_rate)}{t.errors ? ` (${t.errors} failed)` : ""}</td>
                  <td className="td tabular-nums">{fmtMs(t.avg_ms)}</td><td className="td tabular-nums">{fmtMs(t.max_ms)}</td><td className="td text-muted">{fmtDate(t.last_used)}</td>
                </tr>))}</tbody>
            </table>
          </div>
          <div>{sel ? <ToolDetailPanel name={sel} q={q} /> : <div className="rounded-lg border border-dashed border-line py-10 text-center text-muted">Select a tool to inspect it.</div>}</div>
        </div>
      )}
    </div>
  );
}
