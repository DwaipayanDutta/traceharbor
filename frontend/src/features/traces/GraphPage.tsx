import { useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api, qs } from "../../lib/api";
import { fmtDate, fmtMs } from "../../lib/format";
import { useScope } from "../../hooks/useApp";
import { ScopeBar } from "../../app/Layout";
import { Empty, ErrorState, Loading, StatusPill } from "../../components/ui";

export default function GraphPage() {
  const scope = useScope();
  const [q, setQ] = useState("");
  const query = qs({ project: scope.project, environment: scope.environment, started_after: scope.startedAfter(), q, limit: 30 });
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ["traces", "graph-picker", query], queryFn: () => api.traces(query) });
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-base font-semibold">Execution Graph</h1><ScopeBar /></div>
      <p className="text-muted">Pick a trace to open its graph. The first failed span is preselected.</p>
      <input data-search aria-label="Search traces" className="field w-72" placeholder="Search traces  ( / )" value={q} onChange={(e) => setQ(e.target.value)} />
      {isLoading && <Loading />}
      {error && <ErrorState error={error} retry={() => refetch()} />}
      {data && data.items.length === 0 && <Empty title="No traces yet">Run an instrumented agent and its graph will appear here.</Empty>}
      {data && data.items.length > 0 && (
        <ul className="divide-y divide-line rounded-lg border border-line bg-panel">
          {data.items.map((t) => (
            <li key={t.id}><Link to={`/graph/${t.id}`} className="flex items-center gap-3 px-3 py-2 hover:bg-raised">
              <span className="font-medium">{t.name}</span><StatusPill status={t.status} />
              <span className="text-muted">{t.span_count} spans · {fmtMs(t.duration_ms)}</span><span className="ml-auto text-muted">{fmtDate(t.started_at)}</span>
            </Link></li>
          ))}
        </ul>
      )}
    </div>
  );
}
