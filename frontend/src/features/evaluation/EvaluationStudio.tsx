import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BarChart3, CheckCircle, ChevronDown, ChevronRight, Database,
  FlaskConical, Plus, Trash2, XCircle,
} from "lucide-react";
import { api } from "../../lib/api";
import { fmtDate, fmtPct, shortId } from "../../lib/format";
import { Empty, ErrorState, Loading, StatusPill } from "../../components/ui";
import type { DatasetOut, EvaluationOut, ExperimentOut, TraceRow } from "../../types";

// ---------------------------------------------------------------------------
// Shared constants
// ---------------------------------------------------------------------------

const EVALUATOR_TYPES = [
  "exact_match", "contains", "regex", "json_schema", "required_fields",
  "numeric_threshold", "latency_threshold", "tool_call_correctness",
  "custom_python", "llm_judge",
] as const;

type Tab = "evaluators" | "datasets" | "experiments";

// ---------------------------------------------------------------------------
// Score badge
// ---------------------------------------------------------------------------
function ScoreBadge({ score, passed }: { score: number | null; passed: boolean }) {
  const pct = score !== null ? `${Math.round(score * 100)}%` : "—";
  return (
    <span className={`inline-flex items-center gap-1 rounded px-1.5 py-px text-[11px] font-medium
      ${passed ? "bg-ok/15 text-ok" : "bg-err/15 text-err"}`}>
      {passed
        ? <CheckCircle className="h-3 w-3" />
        : <XCircle className="h-3 w-3" />}
      {pct}
    </span>
  );
}

// ---------------------------------------------------------------------------
// Evaluators tab
// ---------------------------------------------------------------------------

function EvaluatorForm({ onDone }: { onDone: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [type, setType] = useState<string>("exact_match");
  const [configJson, setConfigJson] = useState("{}");
  const [err, setErr] = useState<string | null>(null);

  const mut = useMutation({
    mutationFn: () => {
      let cfg: Record<string, unknown>;
      try { cfg = JSON.parse(configJson || "{}"); } catch (e) { throw new Error(`Config JSON: ${(e as Error).message}`); }
      return api.createEvaluator({ name, evaluator_type: type, configuration: cfg });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["evaluators"] }); onDone(); },
    onError: (e) => setErr((e as Error).message),
  });

  return (
    <div className="space-y-3 rounded-lg border border-line p-4">
      <div className="text-sm font-medium">New Evaluator</div>
      <div className="flex flex-wrap gap-2">
        <input className="field min-w-[180px] flex-1" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
        <select className="field" value={type} onChange={(e) => setType(e.target.value)}>
          {EVALUATOR_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
      </div>
      <textarea
        className="field min-h-[70px] w-full font-mono text-xs"
        placeholder='{"field": "actual_output"}'
        value={configJson}
        onChange={(e) => setConfigJson(e.target.value)}
      />
      {err && <div className="text-xs text-err">{err}</div>}
      <div className="flex gap-2">
        <button className="btn" disabled={!name.trim() || mut.isPending} onClick={() => mut.mutate()}>
          {mut.isPending ? "Creating…" : "Create"}
        </button>
        <button className="btn-ghost" onClick={onDone}>Cancel</button>
      </div>
    </div>
  );
}

function EvaluatorsTab() {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const q = useQuery({ queryKey: ["evaluators"], queryFn: () => api.listEvaluators() });
  const del = useMutation({
    mutationFn: (id: string) => api.deleteEvaluator(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["evaluators"] }),
  });
  const items = q.data?.items ?? [];

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">Evaluators ({q.data?.total ?? 0})</span>
        <button className="btn-ghost text-xs" onClick={() => setAdding((v) => !v)}>
          <Plus className="h-3 w-3" />{adding ? "Cancel" : "New evaluator"}
        </button>
      </div>
      {adding && <EvaluatorForm onDone={() => setAdding(false)} />}
      {q.isLoading ? <Loading /> :
       q.error ? <ErrorState error={q.error} retry={() => q.refetch()} /> :
       items.length === 0 ? <Empty title="No evaluators yet">Create an evaluator to get started.</Empty> : (
        <div className="rounded-lg border border-line">
          {items.map((ev: EvaluationOut) => (
            <div key={ev.id} className="flex items-center gap-3 border-b border-line px-3 py-2.5 last:border-0">
              <span className="rounded bg-accent/10 px-1.5 py-px text-[11px] font-medium text-accent border border-accent/20">
                {ev.evaluator_type}
              </span>
              <span className="flex-1 text-sm font-medium">{ev.name}</span>
              <span className="font-mono text-[11px] text-muted">{shortId(ev.id)}</span>
              <span className="text-[11px] text-muted">{fmtDate(ev.created_at)}</span>
              <button className="btn-ghost" onClick={() => del.mutate(ev.id)} title="Delete">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Datasets tab
// ---------------------------------------------------------------------------

function DatasetItem({ item }: { item: { input: unknown; expected_output: unknown; id: string } }) {
  const [open, setOpen] = useState(false);
  const previewIn = typeof item.input === "string" ? item.input : JSON.stringify(item.input);
  const previewOut = typeof item.expected_output === "string" ? item.expected_output : JSON.stringify(item.expected_output);
  return (
    <div className="border-b border-line last:border-0">
      <button className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-raised text-xs"
        onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown className="h-3 w-3 shrink-0 text-muted" /> : <ChevronRight className="h-3 w-3 shrink-0 text-muted" />}
        <span className="flex-1 font-mono text-muted truncate">{previewIn.slice(0, 60)}</span>
        {item.expected_output !== null && item.expected_output !== undefined && (
          <span className="text-muted">→ {previewOut.slice(0, 40)}</span>
        )}
      </button>
      {open && (
        <div className="bg-raised px-6 pb-2 pt-1 font-mono text-xs">
          <div><span className="text-muted">input: </span>{JSON.stringify(item.input)}</div>
          <div><span className="text-muted">expected: </span>{JSON.stringify(item.expected_output)}</div>
        </div>
      )}
    </div>
  );
}

function AddDatasetItemInline({ datasetId }: { datasetId: string }) {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [inputText, setInputText] = useState('""');
  const [expectedText, setExpectedText] = useState('""');
  const [err, setErr] = useState<string | null>(null);

  const mut = useMutation({
    mutationFn: () => {
      let parsedIn: unknown;
      let parsedOut: unknown = null;
      try { parsedIn = JSON.parse(inputText || "null"); } catch (e) { throw new Error(`Input JSON: ${(e as Error).message}`); }
      if (expectedText.trim()) {
        try { parsedOut = JSON.parse(expectedText); } catch (e) { throw new Error(`Expected JSON: ${(e as Error).message}`); }
      }
      return api.addDatasetItem(datasetId, { input: parsedIn, expected_output: parsedOut });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["dataset", datasetId] });
      qc.invalidateQueries({ queryKey: ["datasets"] });
      setOpen(false);
      setErr(null);
    },
    onError: (e) => setErr((e as Error).message),
  });

  if (!open) {
    return (
      <div className="border-t border-line px-3 py-1.5">
        <button type="button" className="btn-ghost text-xs" onClick={() => setOpen(true)}>
          <Plus className="h-3 w-3" />Add item
        </button>
      </div>
    );
  }
  return (
    <div className="space-y-2 border-t border-line bg-raised p-3 text-xs">
      <div className="grid gap-2 md:grid-cols-2">
        <input className="field font-mono" aria-label="Item input JSON" placeholder='Input JSON (e.g. "What is 2+2?")' value={inputText} onChange={(e) => setInputText(e.target.value)} />
        <input className="field font-mono" aria-label="Item expected output JSON" placeholder='Expected JSON (e.g. "4")' value={expectedText} onChange={(e) => setExpectedText(e.target.value)} />
      </div>
      {err && <div className="text-err">{err}</div>}
      <div className="flex gap-2">
        <button type="button" className="btn" disabled={mut.isPending} onClick={() => mut.mutate()}>Add</button>
        <button type="button" className="btn-ghost" onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </div>
  );
}

function DatasetForm({ onDone }: { onDone: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [itemsJson, setItemsJson] = useState(
    JSON.stringify([{ input: "What is 2+2?", expected_output: "4" }], null, 2)
  );
  const [err, setErr] = useState<string | null>(null);

  const mut = useMutation({
    mutationFn: () => {
      let items: { input: unknown; expected_output?: unknown }[];
      try { items = JSON.parse(itemsJson); } catch (e) { throw new Error(`Items JSON: ${(e as Error).message}`); }
      return api.createDataset({ name, items });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["datasets"] }); onDone(); },
    onError: (e) => setErr((e as Error).message),
  });

  return (
    <div className="space-y-3 rounded-lg border border-line p-4">
      <div className="text-sm font-medium">New Dataset</div>
      <input className="field w-full" placeholder="Dataset name" value={name} onChange={(e) => setName(e.target.value)} />
      <div className="text-xs text-muted">Items (JSON array of <code>{"{ input, expected_output }"}</code>)</div>
      <textarea
        className="field min-h-[120px] w-full font-mono text-xs"
        value={itemsJson}
        onChange={(e) => setItemsJson(e.target.value)}
      />
      {err && <div className="text-xs text-err">{err}</div>}
      <div className="flex gap-2">
        <button className="btn" disabled={!name.trim() || mut.isPending} onClick={() => mut.mutate()}>
          {mut.isPending ? "Creating…" : "Create Dataset"}
        </button>
        <button className="btn-ghost" onClick={onDone}>Cancel</button>
      </div>
    </div>
  );
}

function DatasetsTab() {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["datasets"], queryFn: () => api.listDatasets() });
  const del = useMutation({
    mutationFn: (id: string) => api.deleteDataset(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["datasets"] }),
  });
  const detailQ = useQuery({
    queryKey: ["dataset", expanded],
    queryFn: () => api.getDataset(expanded!),
    enabled: !!expanded,
  });

  const items = q.data?.items ?? [];

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">Datasets ({q.data?.total ?? 0})</span>
        <button className="btn-ghost text-xs" onClick={() => setAdding((v) => !v)}>
          <Plus className="h-3 w-3" />{adding ? "Cancel" : "New dataset"}
        </button>
      </div>
      {adding && <DatasetForm onDone={() => setAdding(false)} />}
      {q.isLoading ? <Loading /> :
       q.error ? <ErrorState error={q.error} retry={() => q.refetch()} /> :
       items.length === 0 ? <Empty title="No datasets yet">Create a dataset with input/output pairs.</Empty> : (
        <div className="space-y-2">
          {items.map((ds: DatasetOut) => (
            <div key={ds.id} className="rounded-lg border border-line">
              <div className="flex items-center gap-2 border-b border-line px-3 py-2">
                <button className="flex flex-1 items-center gap-2 text-left"
                  onClick={() => setExpanded(expanded === ds.id ? null : ds.id)}>
                  {expanded === ds.id
                    ? <ChevronDown className="h-4 w-4 shrink-0 text-muted" />
                    : <ChevronRight className="h-4 w-4 shrink-0 text-muted" />}
                  <span className="flex-1 font-medium text-sm">{ds.name}</span>
                  <span className="text-[11px] text-muted">{ds.item_count} items · {fmtDate(ds.created_at)}</span>
                  <span className="font-mono text-[11px] text-muted">{shortId(ds.id)}</span>
                </button>
                <button className="btn-ghost" onClick={() => del.mutate(ds.id)} title="Delete dataset">
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
              {expanded === ds.id && (
                <div>
                  {detailQ.isLoading ? <div className="p-3"><Loading /></div> :
                   detailQ.data ? (
                    <>
                      {(detailQ.data as DatasetOut).items.map((item) => (
                        <DatasetItem key={item.id} item={item} />
                      ))}
                      <AddDatasetItemInline datasetId={ds.id} />
                    </>
                   ) : <div className="p-3 text-sm text-muted">No items.</div>}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Experiments tab
// ---------------------------------------------------------------------------

function ResultRow({ r }: { r: import("../../types").EvaluationResultOut }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-b border-line last:border-0">
      <button className="flex w-full items-center gap-3 px-3 py-2 text-left text-xs hover:bg-raised"
        onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown className="h-3 w-3 shrink-0 text-muted" /> : <ChevronRight className="h-3 w-3 shrink-0 text-muted" />}
        <ScoreBadge score={r.score} passed={r.passed} />
        <span className="flex-1 font-medium">{r.evaluator_name}</span>
        <span className="text-[11px] text-muted">{r.evaluator_type}</span>
        {r.trace_id && (
          <Link
            className="font-mono text-[11px] text-accent hover:underline"
            to={`/traces/${r.trace_id}`}
            onClick={(e) => e.stopPropagation()}
          >
            trace:{shortId(r.trace_id)}
          </Link>
        )}
      </button>
      {open && (
        <div className="bg-raised px-6 pb-2 pt-1 text-xs">
          <div className="mb-1 text-muted">{r.reason}</div>
          {Object.keys(r.details).length > 0 && (
            <pre className="overflow-x-auto text-[11px] text-muted">{JSON.stringify(r.details, null, 2)}</pre>
          )}
        </div>
      )}
    </div>
  );
}

function ExperimentDetail({ id }: { id: string }) {
  const q = useQuery({ queryKey: ["experiment", id], queryFn: () => api.getExperiment(id) });
  if (q.isLoading) return <Loading />;
  if (q.error) return <ErrorState error={q.error} retry={() => q.refetch()} />;
  const exp = q.data as ExperimentOut;
  const summary = exp.summary;

  return (
    <div className="space-y-3 mt-3">
      {summary && (
        <>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[
              { label: "Total", value: String(summary.total_results) },
              { label: "Passed", value: String(summary.pass_count) },
              { label: "Failed", value: String(summary.fail_count) },
              { label: "Avg score", value: summary.avg_score !== null ? `${Math.round(summary.avg_score * 100)}%` : "—" },
            ].map(({ label, value }) => (
              <div key={label} className="rounded-lg border border-line bg-raised px-3 py-2">
                <div className="text-[11px] text-muted uppercase tracking-wide">{label}</div>
                <div className="text-lg font-semibold">{value}</div>
              </div>
            ))}
          </div>
          {Object.keys(summary.by_evaluator).length > 0 && (
            <div className="flex flex-wrap gap-2">
              {Object.entries(summary.by_evaluator).map(([eid, ev]) => (
                <div key={eid} className="rounded border border-line bg-raised px-2.5 py-1 text-xs">
                  <span className="font-medium">{ev.name}</span>{" "}
                  <span className="text-muted">({ev.type})</span>:{" "}
                  <span className="font-medium text-accent">{fmtPct(ev.pass_rate)}</span> pass
                </div>
              ))}
            </div>
          )}
        </>
      )}
      <div className="rounded-lg border border-line">
        <div className="border-b border-line px-3 py-2 text-xs font-medium text-muted uppercase tracking-wide">
          Results ({exp.results.length})
        </div>
        {exp.results.length === 0 ? (
          <div className="p-4 text-sm text-muted">No results yet.</div>
        ) : (
          exp.results.map((r) => <ResultRow key={r.id} r={r} />)
        )}
      </div>
    </div>
  );
}

function ExperimentForm({ evaluators, datasets, onDone }: {
  evaluators: EvaluationOut[]; datasets: DatasetOut[]; onDone: () => void;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [datasetId, setDatasetId] = useState(datasets[0]?.id ?? "");
  const [evaluatorIds, setEvaluatorIds] = useState<string[]>(evaluators[0] ? [evaluators[0].id] : []);
  const [traceIds, setTraceIds] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const recentTracesQ = useQuery({ queryKey: ["traces", "eval-picker"], queryFn: () => api.traces("limit=50") });
  const recentTraces: TraceRow[] = recentTracesQ.data?.items ?? [];

  const appendTraceId = (id: string) => {
    if (!id) return;
    setTraceIds((prev) => (prev.trim() ? `${prev.trim()}, ${id}` : id));
  };

  const mut = useMutation({
    mutationFn: () => {
      const tids = traceIds.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);
      return api.createExperiment({
        name, dataset_id: datasetId, evaluator_ids: evaluatorIds,
        trace_ids: tids,
      });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["experiments"] }); onDone(); },
    onError: (e) => setErr((e as Error).message),
  });

  function toggleEvaluator(id: string) {
    setEvaluatorIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  }

  if (datasets.length === 0 || evaluators.length === 0) {
    return (
      <div className="rounded-lg border border-line p-4 text-sm text-muted">
        {datasets.length === 0 ? "Create a dataset first." : "Create at least one evaluator first."}
      </div>
    );
  }

  return (
    <div className="space-y-3 rounded-lg border border-line p-4">
      <div className="text-sm font-medium">New Experiment</div>
      <input className="field w-full" placeholder="Experiment name" value={name} onChange={(e) => setName(e.target.value)} />
      <div className="flex flex-wrap gap-2">
        <select className="field flex-1" value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {datasets.map((ds) => <option key={ds.id} value={ds.id}>{ds.name} ({ds.item_count} items)</option>)}
        </select>
      </div>
      <div>
        <div className="mb-1 text-xs font-medium text-muted">Evaluators</div>
        <div className="flex flex-wrap gap-2">
          {evaluators.map((ev) => (
            <label key={ev.id} className={`flex cursor-pointer items-center gap-1.5 rounded border px-2 py-1 text-xs
              ${evaluatorIds.includes(ev.id) ? "border-accent bg-accent/10 text-accent" : "border-line text-muted"}`}>
              <input type="checkbox" className="sr-only" checked={evaluatorIds.includes(ev.id)}
                onChange={() => toggleEvaluator(ev.id)} />
              {ev.name}
            </label>
          ))}
        </div>
      </div>
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="text-xs text-muted">Trace IDs to evaluate (optional, one per line or comma-separated)</div>
          {recentTraces.length > 0 && (
            <select
              aria-label="Add trace to experiment"
              className="field text-xs"
              value=""
              onChange={(e) => appendTraceId(e.target.value)}
            >
              <option value="">+ Pick recent trace…</option>
              {recentTraces.map((t) => (
                <option key={t.id} value={t.id}>{t.name} ({t.status}) · {shortId(t.id)}</option>
              ))}
            </select>
          )}
        </div>
        <textarea
          className="field min-h-[60px] w-full font-mono text-xs"
          placeholder="trace_id_1, trace_id_2, …"
          value={traceIds}
          onChange={(e) => setTraceIds(e.target.value)}
        />
      </div>
      {err && <div className="text-xs text-err">{err}</div>}
      <div className="flex gap-2">
        <button className="btn" disabled={!name.trim() || !datasetId || evaluatorIds.length === 0 || mut.isPending}
          onClick={() => mut.mutate()}>
          {mut.isPending ? "Running…" : "Run Experiment"}
        </button>
        <button className="btn-ghost" onClick={onDone}>Cancel</button>
      </div>
    </div>
  );
}

function ExperimentsTab() {
  const [adding, setAdding] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);

  const q = useQuery({ queryKey: ["experiments"], queryFn: () => api.listExperiments() });
  const evQ = useQuery({ queryKey: ["evaluators"], queryFn: () => api.listEvaluators() });
  const dsQ = useQuery({ queryKey: ["datasets"], queryFn: () => api.listDatasets() });

  const experiments = q.data?.items ?? [];
  const evaluators = (evQ.data?.items ?? []) as EvaluationOut[];
  const datasets = (dsQ.data?.items ?? []) as DatasetOut[];

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">Experiments ({q.data?.total ?? 0})</span>
        <button className="btn-ghost text-xs" onClick={() => setAdding((v) => !v)}>
          <Plus className="h-3 w-3" />{adding ? "Cancel" : "New experiment"}
        </button>
      </div>
      {adding && (
        <ExperimentForm evaluators={evaluators} datasets={datasets} onDone={() => setAdding(false)} />
      )}
      {q.isLoading ? <Loading /> :
       q.error ? <ErrorState error={q.error} retry={() => q.refetch()} /> :
       experiments.length === 0 ? <Empty title="No experiments yet">Run an experiment to compare evaluator results.</Empty> : (
        <div className="space-y-2">
          {experiments.map((exp) => (
            <div key={exp.id} className="rounded-lg border border-line">
              <button
                className="flex w-full items-center gap-3 px-3 py-2.5 text-left hover:bg-raised"
                onClick={() => setSelected(selected === exp.id ? null : exp.id)}
              >
                {selected === exp.id
                  ? <ChevronDown className="h-4 w-4 shrink-0 text-muted" />
                  : <ChevronRight className="h-4 w-4 shrink-0 text-muted" />}
                <StatusPill status={exp.status} />
                <span className="flex-1 font-medium text-sm">{exp.name}</span>
                <span className="font-mono text-[11px] text-muted">{shortId(exp.id)}</span>
                <span className="text-[11px] text-muted">{fmtDate(exp.created_at)}</span>
              </button>
              {selected === exp.id && (
                <div className="border-t border-line px-3 pb-3">
                  <ExperimentDetail id={exp.id} />
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Main page
// ---------------------------------------------------------------------------

export default function EvaluationStudio() {
  const [tab, setTab] = useState<Tab>("evaluators");

  const tabs: { id: Tab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { id: "evaluators", label: "Evaluators", icon: FlaskConical },
    { id: "datasets", label: "Datasets", icon: Database },
    { id: "experiments", label: "Experiments", icon: BarChart3 },
  ];

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold">Evaluation Studio</h1>
        <p className="text-sm text-muted">Define evaluators, manage datasets, and run experiments to score agent behavior.</p>
      </div>

      {/* Tab bar */}
      <div className="flex gap-1 rounded-lg border border-line bg-panel p-1">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id}
            className={`flex flex-1 items-center justify-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition-colors
              ${tab === id ? "bg-raised font-medium text-fg shadow-sm" : "text-muted hover:text-fg"}`}
            onClick={() => setTab(id)}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </div>

      {tab === "evaluators" && <EvaluatorsTab />}
      {tab === "datasets" && <DatasetsTab />}
      {tab === "experiments" && <ExperimentsTab />}
    </div>
  );
}
