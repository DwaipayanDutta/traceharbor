import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, SpanRow, TraceRow } from "./api";

const PAGE = 25;
const fmtMs = (v: number | null) => (v == null ? "-" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(1)} ms`);
const ago = (iso: string) => new Date(iso).toLocaleString();

function Status({ s }: { s: string }) {
  return <span className={`pill ${s}`}>{s}</span>;
}

function useLive() {
  const qc = useQueryClient();
  const [live, setLive] = useState(false);
  useEffect(() => {
    const es = new EventSource("/api/v1/stream");
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    es.addEventListener("traces.updated", () => qc.invalidateQueries({ queryKey: ["traces"] }));
    es.addEventListener("traces.updated", () => qc.invalidateQueries({ queryKey: ["spans"] }));
    return () => es.close();
  }, [qc]);
  return live;
}

function Json({ value }: { value: unknown }) {
  if (value === null || value === undefined) return <div className="muted">none captured</div>;
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

function TraceList({ onOpen }: { onOpen: (t: TraceRow) => void }) {
  const qc = useQueryClient();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const qs = useMemo(() => {
    const p = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
    if (q) p.set("q", q);
    if (status) p.set("status", status);
    return p;
  }, [q, status, offset]);
  const { data, error, isLoading } = useQuery({ queryKey: ["traces", qs.toString()], queryFn: () => api.traces(qs) });
  const del = useMutation({ mutationFn: api.remove, onSuccess: () => qc.invalidateQueries({ queryKey: ["traces"] }) });

  return (
    <section>
      <div className="toolbar">
        <input placeholder="Search name or trace ID" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
        <select value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
          <option value="">All statuses</option><option>ok</option><option>error</option><option>running</option>
        </select>
        <span className="muted">{data ? `${data.total} traces` : ""}</span>
      </div>
      {isLoading && <div className="state">Loading traces...</div>}
      {error && <div className="state err">Could not load traces: {(error as Error).message}</div>}
      {data && data.items.length === 0 && (
        <div className="state">
          No traces yet. Instrument an agent:
          <pre className="json">{`from tracenest import init, observe\ninit(project="default")\n\n@observe\ndef my_agent(q): ...`}</pre>
        </div>
      )}
      {data && data.items.length > 0 && (
        <table>
          <thead><tr><th>Name</th><th>Status</th><th>Started</th><th>Duration</th><th>Spans</th><th>Errors</th><th>Tokens</th><th /></tr></thead>
          <tbody>
            {data.items.map((t) => (
              <tr key={t.id} onClick={() => onOpen(t)} className="row">
                <td><div>{t.name}</div><div className="muted mono">{t.id}</div></td>
                <td><Status s={t.status} /></td><td>{ago(t.started_at)}</td><td>{fmtMs(t.duration_ms)}</td>
                <td>{t.span_count}</td><td>{t.error_count || "-"}</td><td>{t.total_tokens ?? "-"}</td>
                <td onClick={(e) => e.stopPropagation()}>
                  <button className="ghost" onClick={() => navigator.clipboard?.writeText(t.id)}>Copy ID</button>
                  <button className="ghost danger" onClick={() => confirm("Delete this trace?") && del.mutate(t.id)}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data && data.total > PAGE && (
        <div className="toolbar">
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</button>
          <button disabled={offset + PAGE >= data.total} onClick={() => setOffset(offset + PAGE)}>Next</button>
        </div>
      )}
    </section>
  );
}

function SpanTree({ spans, selected, onSelect }: { spans: SpanRow[]; selected: string | null; onSelect: (id: string) => void }) {
  const kids = useMemo(() => {
    const ids = new Set(spans.map((s) => s.id));
    const m = new Map<string | null, SpanRow[]>();
    spans.forEach((s) => { const k = s.parent_span_id && ids.has(s.parent_span_id) ? s.parent_span_id : null; m.set(k, [...(m.get(k) ?? []), s]); });
    return m;
  }, [spans]);
  const render = (parent: string | null, depth: number): JSX.Element[] =>
    (kids.get(parent) ?? []).flatMap((s) => [
      <div key={s.id} className={`node ${selected === s.id ? "sel" : ""}`} style={{ paddingLeft: 8 + depth * 16 }} onClick={() => onSelect(s.id)}>
        <span className={`dot ${s.status}`} /> {s.name} <span className="muted">{s.span_type} · {fmtMs(s.duration_ms)}</span>
      </div>,
      ...render(s.id, depth + 1),
    ]);
  return <div className="tree">{render(null, 0)}</div>;
}

function TraceDetail({ trace, onBack }: { trace: TraceRow; onBack: () => void }) {
  const [sel, setSel] = useState<string | null>(null);
  const spans = useQuery({ queryKey: ["spans", trace.id], queryFn: () => api.spans(trace.id) });
  const detail = useQuery({ queryKey: ["span", trace.id, sel], queryFn: () => api.span(trace.id, sel!), enabled: !!sel });
  useEffect(() => { if (!sel && spans.data?.items.length) setSel(spans.data.items[0].id); }, [spans.data, sel]);
  const d = detail.data;
  return (
    <section>
      <div className="toolbar"><button onClick={onBack}>Back</button><h2>{trace.name}</h2><Status s={trace.status} />
        <a className="btn" href={`/api/v1/traces/${trace.id}/export`}>Export bundle</a></div>
      {spans.isLoading && <div className="state">Loading spans...</div>}
      {spans.error && <div className="state err">{(spans.error as Error).message}</div>}
      {spans.data && (
        <div className="split">
          <SpanTree spans={spans.data.items} selected={sel} onSelect={setSel} />
          <div className="panel">
            {!d && <div className="muted">Select a span</div>}
            {d && (<>
              <h3>{d.name} <Status s={d.status} /></h3>
              <div className="muted">{d.span_type} · {fmtMs(d.duration_ms)} · {ago(d.started_at)}</div>
              {d.error && (<><h4>Error</h4><div className="errbox"><b>{d.error.type}</b>: {d.error.message}<pre>{d.error.stacktrace}</pre></div></>)}
              <h4>Input</h4><Json value={d.input} />
              <h4>Output</h4><Json value={d.output} />
              <h4>Attributes</h4><Json value={d.attributes} />
              {d.events.length > 0 && (<><h4>Events</h4><Json value={d.events} /></>)}
            </>)}
          </div>
        </div>
      )}
    </section>
  );
}

export default function App() {
  const live = useLive();
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15000 });
  const [open, setOpen] = useState<TraceRow | null>(null);
  return (
    <div className="app">
      <header>
        <b>TraceNest</b><span className="muted">Observe. Debug. Replay. Evaluate.</span>
        <span className="spacer" />
        <span className={`live ${live ? "on" : ""}`}>{live ? "live" : "offline"}</span>
        <span className="muted">{health.data ? `v${health.data.version}` : health.error ? "server unreachable" : ""}</span>
      </header>
      <main>{open ? <TraceDetail trace={open} onBack={() => setOpen(null)} /> : <TraceList onOpen={setOpen} />}</main>
      <footer className="muted">Data stays on this machine. No telemetry is sent anywhere.</footer>
    </div>
  );
}
