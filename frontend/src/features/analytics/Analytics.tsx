import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../../lib/api";
import { fmtInt, fmtMs, fmtUsd } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { Card, Empty, ErrorState, Loading } from "../../components/ui";

const axis = { stroke: "rgb(var(--muted))", fontSize: 11 } as const;
const tip = { contentStyle: { background: "rgb(var(--panel))", border: "1px solid rgb(var(--line))", borderRadius: 6, fontSize: 12 } };
const label = (b: string, bucket: string) => (bucket === "day" ? b.slice(5, 10) : b.slice(5, 13).replace("T", " ") + "h");

export default function Analytics() {
  const scope = useScope();
  const [bucket, setBucket] = useState<"hour" | "day">("day");
  const q = scope.query();
  const ts = useQuery({ queryKey: ["timeseries", q, bucket], queryFn: () => api.timeseries(`${q}&bucket=${bucket}`) });
  const tools = useQuery({ queryKey: ["tools", q], queryFn: () => api.tools(q) });
  const models = useQuery({ queryKey: ["models", q], queryFn: () => api.models(q) });
  const agents = useQuery({ queryKey: ["agents", q], queryFn: () => api.agents(q) });
  const err = ts.error || tools.error || models.error || agents.error;
  const series = (ts.data?.items ?? []).map((p) => ({ ...p, name: label(p.bucket, bucket), ok: p.total - p.errors }));
  const hasCost = (models.data?.items ?? []).some((m) => m.cost_usd != null);
  const hasTokens = (models.data?.items ?? []).some((m) => m.total_tokens != null);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-base font-semibold">Analytics</h1>
        <div className="flex items-center gap-2">
          <select aria-label="Bucket" className="field" value={bucket} onChange={(e) => setBucket(e.target.value as "hour" | "day")}><option value="hour">Per hour</option><option value="day">Per day</option></select>
          <ScopeBar /></div></div>
      {ts.isLoading && <Loading />}
      {err && <ErrorState error={err} />}
      {ts.data && series.length === 0 && <Empty title="No data in this range">Charts are drawn only from recorded traces.</Empty>}
      {series.length > 0 && (
        <div className="grid gap-3 lg:grid-cols-2">
          <Card title="Executions and failures">
            <div className="h-60"><ResponsiveContainer><BarChart data={series}><CartesianGrid stroke="rgb(var(--line))" vertical={false} /><XAxis dataKey="name" {...axis} /><YAxis allowDecimals={false} {...axis} />
              <Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 12 }} /><Bar dataKey="ok" name="Succeeded" stackId="a" fill="rgb(var(--ok))" /><Bar dataKey="errors" name="Failed" stackId="a" fill="rgb(var(--err))" /></BarChart></ResponsiveContainer></div>
          </Card>
          <Card title="Latency percentiles">
            <div className="h-60"><ResponsiveContainer><LineChart data={series}><CartesianGrid stroke="rgb(var(--line))" vertical={false} /><XAxis dataKey="name" {...axis} /><YAxis {...axis} tickFormatter={(v) => fmtMs(v as number)} width={64} />
              <Tooltip {...tip} formatter={(v) => fmtMs(v as number)} /><Legend wrapperStyle={{ fontSize: 12 }} />
              <Line type="monotone" dataKey="p50_ms" name="P50" stroke="rgb(var(--accent))" dot={false} connectNulls /><Line type="monotone" dataKey="p95_ms" name="P95" stroke="rgb(var(--warn))" dot={false} connectNulls /></LineChart></ResponsiveContainer></div>
          </Card>
        </div>
      )}
      <div className="grid gap-3 lg:grid-cols-2">
        <Card title="Agent performance">
          {agents.data && agents.data.items.length === 0 ? <div className="text-muted">No spans with span_type="agent".</div> : (
            <table className="w-full"><thead><tr><th className="th">Agent</th><th className="th">Runs</th><th className="th">Errors</th><th className="th">Avg</th><th className="th">Max</th></tr></thead>
              <tbody>{agents.data?.items.map((a) => <tr key={a.name} className="border-t border-line"><td className="td">{a.name}</td><td className="td tabular-nums">{a.runs}</td><td className={`td tabular-nums ${a.errors ? "text-err" : ""}`}>{a.errors}</td><td className="td tabular-nums">{fmtMs(a.avg_ms)}</td><td className="td tabular-nums">{fmtMs(a.max_ms)}</td></tr>)}</tbody></table>)}
        </Card>
        <Card title="Tool performance">
          {tools.data && tools.data.items.length === 0 ? <div className="text-muted">No tool calls recorded.</div> : (
            <table className="w-full"><thead><tr><th className="th">Tool</th><th className="th">Calls</th><th className="th">Failed</th><th className="th">Avg</th><th className="th">Max</th></tr></thead>
              <tbody>{tools.data?.items.map((t) => <tr key={t.name} className="border-t border-line"><td className="td">{t.name}</td><td className="td tabular-nums">{t.invocations}</td><td className={`td tabular-nums ${t.errors ? "text-err" : ""}`}>{t.errors}</td><td className="td tabular-nums">{fmtMs(t.avg_ms)}</td><td className="td tabular-nums">{fmtMs(t.max_ms)}</td></tr>)}</tbody></table>)}
        </Card>
        <Card title="Model usage" className="lg:col-span-2">
          {models.data && models.data.items.length === 0 ? <div className="text-muted">No spans reported a model (set <code>span.set_model(...)</code>).</div> : (
            <div className="grid gap-3 lg:grid-cols-2">
              <table className="w-full"><thead><tr><th className="th">Model</th><th className="th">Calls</th>{hasTokens && <th className="th">Tokens</th>}{hasCost && <th className="th">Est. cost</th>}<th className="th">Avg</th></tr></thead>
                <tbody>{models.data?.items.map((m) => <tr key={m.model} className="border-t border-line"><td className="td">{m.model}</td><td className="td tabular-nums">{m.calls}</td>{hasTokens && <td className="td tabular-nums">{fmtInt(m.total_tokens)}</td>}{hasCost && <td className="td tabular-nums">{fmtUsd(m.cost_usd)}</td>}<td className="td tabular-nums">{fmtMs(m.avg_ms)}</td></tr>)}</tbody></table>
              {hasTokens && <div className="h-48"><ResponsiveContainer><BarChart data={models.data?.items}><CartesianGrid stroke="rgb(var(--line))" vertical={false} /><XAxis dataKey="model" {...axis} /><YAxis {...axis} /><Tooltip {...tip} /><Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="prompt_tokens" name="Prompt" stackId="t" fill="rgb(var(--accent))" /><Bar dataKey="completion_tokens" name="Completion" stackId="t" fill="rgb(var(--ok))" /></BarChart></ResponsiveContainer></div>}
            </div>)}
          {!hasCost && models.data && models.data.items.length > 0 && <div className="mt-2 text-[11px] text-muted">Cost is shown only when you configure model pricing in <code>init(pricing=...)</code>.</div>}
        </Card>
      </div>
    </div>
  );
}
