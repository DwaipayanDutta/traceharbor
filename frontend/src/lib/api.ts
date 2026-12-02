import type {
  AgentRow, ApiKeyRow, DatasetItemOut, DatasetOut, EvaluationOut, ExperimentOut,
  Facets, Graph, Health, ModelRow, Overview, Page, Project, ReplayDiff, ReplayOut,
  SeriesPoint, ServerSettings, SpanDetail, SpanRow, Timeline, ToolDetail, ToolRow,
  TraceComparison, TraceDiagnostics, TraceRow,
} from "../types";

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error?.message ?? msg; } catch { /* non-JSON error */ }
    throw new ApiError(r.status, msg);
  }
  if (r.status === 204) return undefined as T;
  return r.json() as Promise<T>;
}

export const qs = (o: Record<string, string | number | boolean | null | undefined>): string => {
  const p = new URLSearchParams();
  Object.entries(o).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") p.set(k, String(v)); });
  return p.toString();
};

const json = (method: string, body: unknown): RequestInit => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export const api = {
  health: () => call<Health>("/api/v1/health"),
  facets: (project?: string) => call<Facets>(`/api/v1/stats/facets?${qs({ project })}`),
  overview: (q: string) => call<Overview>(`/api/v1/stats/overview?${q}`),
  timeseries: (q: string) => call<{ items: SeriesPoint[] }>(`/api/v1/stats/timeseries?${q}`),
  tools: (q: string) => call<{ items: ToolRow[] }>(`/api/v1/stats/tools?${q}`),
  toolDetail: (name: string, q: string) => call<ToolDetail>(`/api/v1/stats/tools/detail?${qs({ name })}&${q}`),
  models: (q: string) => call<{ items: ModelRow[] }>(`/api/v1/stats/models?${q}`),
  agents: (q: string) => call<{ items: AgentRow[] }>(`/api/v1/stats/agents?${q}`),
  traces: (q: string) => call<Page<TraceRow>>(`/api/v1/traces?${q}`),
  trace: (id: string) => call<TraceRow>(`/api/v1/traces/${id}`),
  spans: (id: string) => call<{ items: SpanRow[] }>(`/api/v1/traces/${id}/spans?limit=10000`),
  span: (id: string, sid: string) => call<SpanDetail>(`/api/v1/traces/${id}/spans/${sid}`),
  graph: (id: string) => call<Graph>(`/api/v1/traces/${id}/graph`),
  timeline: (id: string) => call<Timeline>(`/api/v1/traces/${id}/timeline`),
  deleteTrace: (id: string) => call<void>(`/api/v1/traces/${id}`, { method: "DELETE" }),
  exportUrl: (id: string, format: "json" | "markdown" | "pytest" = "json") =>
    format === "json" ? `/api/v1/traces/${id}/export` : `/api/v1/traces/${id}/export?${qs({ format })}`,
  diagnostics: (id: string) => call<TraceDiagnostics>(`/api/v1/traces/${id}/diagnostics`),
  compareTraces: (a: string, b: string) => call<TraceComparison>(`/api/v1/traces/compare?${qs({ a, b })}`),
  settings: () => call<ServerSettings>("/api/v1/settings"),
  patchSettings: (body: unknown) => call<ServerSettings>("/api/v1/settings", json("PATCH", body)),
  projects: () => call<Page<Project>>("/api/v1/projects?limit=200"),
  apiKeys: (pid: string) => call<{ items: ApiKeyRow[] }>(`/api/v1/projects/${pid}/api-keys`),
  createKey: (pid: string, scopes: string[]) => call<{ id: string; key: string }>(`/api/v1/projects/${pid}/api-keys`, json("POST", { scopes })),
  revokeKey: (pid: string, kid: string) => call<void>(`/api/v1/projects/${pid}/api-keys/${kid}`, { method: "DELETE" }),
  // Evaluation
  createEvaluator: (body: { name: string; evaluator_type: string; configuration?: Record<string, unknown> }) =>
    call<EvaluationOut>("/api/v1/evaluations", json("POST", body)),
  listEvaluators: (limit = 100) =>
    call<{ total: number; limit: number; offset: number; items: EvaluationOut[] }>(
      `/api/v1/evaluations?${qs({ limit })}`
    ),
  getEvaluator: (id: string) => call<EvaluationOut>(`/api/v1/evaluations/${id}`),
  deleteEvaluator: (id: string) => call<void>(`/api/v1/evaluations/${id}`, { method: "DELETE" }),
  createDataset: (body: { name: string; items?: { input: unknown; expected_output?: unknown; metadata?: Record<string, unknown> }[] }) =>
    call<DatasetOut>("/api/v1/datasets", json("POST", body)),
  listDatasets: (limit = 100) =>
    call<{ total: number; limit: number; offset: number; items: DatasetOut[] }>(
      `/api/v1/datasets?${qs({ limit })}`
    ),
  getDataset: (id: string) => call<DatasetOut>(`/api/v1/datasets/${id}`),
  addDatasetItem: (id: string, body: { input: unknown; expected_output?: unknown; metadata?: Record<string, unknown> }) =>
    call<DatasetItemOut>(`/api/v1/datasets/${id}/items`, json("POST", body)),
  deleteDataset: (id: string) => call<void>(`/api/v1/datasets/${id}`, { method: "DELETE" }),
  createExperiment: (body: { name: string; dataset_id: string; evaluator_ids: string[]; trace_ids?: string[]; configuration?: Record<string, unknown> }) =>
    call<ExperimentOut>("/api/v1/experiments", json("POST", body)),
  listExperiments: (dataset_id?: string, limit = 50) =>
    call<{ total: number; limit: number; offset: number; items: { id: string; name: string; dataset_id: string; status: string; created_at: string }[] }>(
      `/api/v1/experiments?${qs({ dataset_id, limit })}`
    ),
  getExperiment: (id: string) => call<ExperimentOut>(`/api/v1/experiments/${id}`),

  // Replay
  createReplay: (body: { source_trace_id: string; mode: string; overrides?: unknown[]; configuration?: Record<string, unknown> }) =>
    call<ReplayOut>("/api/v1/replays", json("POST", body)),
  listReplays: (source_trace_id?: string, limit = 50) =>
    call<{ total: number; limit: number; offset: number; items: ReplayOut[] }>(
      `/api/v1/replays?${qs({ source_trace_id, limit })}`
    ),
  getReplay: (id: string) => call<ReplayOut>(`/api/v1/replays/${id}`),
  replayDiff: (id: string) => call<ReplayDiff>(`/api/v1/replays/${id}/diff`),
  cancelReplay: (id: string) => call<ReplayOut>(`/api/v1/replays/${id}/cancel`, { method: "POST" }),
};
