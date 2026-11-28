import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { fmtDate, fmtInt, fmtMs, fmtPct, fmtUsd } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { Card, Empty, ErrorState, Loading, SNIPPET, Stat, StatusPill } from "../../components/ui";

export default function Overview() {
  const scope = useScope();
  const q = scope.query();
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ["overview", q], queryFn: () => api.overview(q) });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-base font-semibold">Overview</h1>
        <div className="flex items-center gap-2">
          <select aria-label="Status filter" className="field" value={scope.status} onChange={(e) => scope.set({ status: e.target.value })}>
            <option value="">Any status</option><option>ok</option><option>error</option><option>running</option>
          </select>
          <ScopeBar />
        </div>
      </div>
      {isLoading && <Loading />}
      {error && <ErrorState error={error} retry={() => refetch()} />}
      {data && data.total === 0 && (
        <Empty title="No executions match these filters">
          Instrument an agent to see data here:<pre className="mx-auto mt-3 w-fit rounded-md border border-line bg-bg p-3 text-left font-mono text-[12px]">{SNIPPET}</pre>
        </Empty>
      )}
      {data && data.total > 0 && (
        <>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-8">
            <Stat label="Executions" value={fmtInt(data.total)} />
            <Stat label="Successful" value={fmtInt(data.ok)} tone="ok" />
            <Stat label="Failed" value={fmtInt(data.error)} tone={data.error ? "err" : undefined} />
            <Stat label="Success rate" value={fmtPct(data.success_rate)} sub={data.running ? `${data.running} still running` : undefined} />
            <Stat label="Avg latency" value={fmtMs(data.avg_latency_ms)} />
            <Stat label="P95 latency" value={fmtMs(data.p95_latency_ms)} sub={`P50 ${fmtMs(data.p50_latency_ms)}`} />
            <Stat label="Tokens" value={fmtInt(data.total_tokens)} sub={data.total_tokens == null ? "none reported" : undefined} />
            <Stat label="Est. cost" value={fmtUsd(data.cost_usd)} sub={data.cost_usd == null ? "no pricing configured" : "from priced models only"} />
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            <Card title="Failure distribution">
              {data.failure_distribution.length === 0 ? <div className="text-muted">No failed spans.</div> : (
                <ul className="space-y-1.5">
                  {data.failure_distribution.map((f) => {
                    const max = data.failure_distribution[0].count;
                    return (
                      <li key={f.error_type} className="flex items-center gap-2">
                        <span className="w-44 truncate font-mono text-[12px]" title={f.error_type}>{f.error_type}</span>
                        <span className="h-2 rounded bg-err/70" style={{ width: `${(f.count / max) * 55}%` }} /><span className="tabular-nums text-muted">{f.count}</span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </Card>
            <Card title="Most frequently failing spans">
              {data.failing_spans.length === 0 ? <div className="text-muted">Nothing is failing.</div> : (
                <table className="w-full"><tbody>
                  {data.failing_spans.map((s) => (
                    <tr key={s.name + s.span_type} className="border-t border-line first:border-0">
                      <td className="py-1.5">{s.name} <span className="text-muted">{s.span_type}</span></td>
                      <td className="py-1.5 text-right tabular-nums text-err">{s.errors} / {s.runs}</td>
                    </tr>
                  ))}
                </tbody></table>
              )}
            </Card>
            <Card title="Recent executions" right={<Link className="text-accent" to="/traces">View all</Link>}>
              <table className="w-full"><tbody>
                {data.recent.map((t) => (
                  <tr key={t.id} className="border-t border-line first:border-0">
                    <td className="py-1.5"><Link className="hover:text-accent" to={`/traces/${t.id}`}>{t.name}</Link><div className="text-[11px] text-muted">{fmtDate(t.started_at)}</div></td>
                    <td className="py-1.5"><StatusPill status={t.status} /></td>
                    <td className="py-1.5 text-right tabular-nums">{fmtMs(t.duration_ms)}</td>
                  </tr>
                ))}
              </tbody></table>
            </Card>
            <Card title="Slowest operations (average)">
              <table className="w-full"><tbody>
                {data.slowest_spans.map((s) => (
                  <tr key={s.name + s.span_type} className="border-t border-line first:border-0">
                    <td className="py-1.5">{s.name} <span className="text-muted">{s.span_type}</span></td>
                    <td className="py-1.5 text-right tabular-nums">{fmtMs(s.avg_ms)} <span className="text-muted">max {fmtMs(s.max_ms)} · {s.count}x</span></td>
                  </tr>
                ))}
              </tbody></table>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
