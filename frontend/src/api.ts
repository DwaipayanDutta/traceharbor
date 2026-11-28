export interface TraceRow {
  id: string; name: string; project: string | null; status: string; started_at: string;
  duration_ms: number | null; span_count: number; error_count: number; total_tokens: number | null;
}
export interface Page<T> { total: number; limit: number; offset: number; items: T[] }
export interface SpanRow {
  id: string; parent_span_id: string | null; name: string; span_type: string; status: string;
  duration_ms: number | null; started_at: string; error_type: string | null; error_message: string | null;
  attributes: Record<string, unknown>;
}
export interface SpanDetail extends SpanRow {
  input: unknown; output: unknown; error: { type?: string; message?: string; stacktrace?: string } | null;
  events: { type: string; payload: unknown; timestamp: string }[];
}

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error?.message ?? msg; } catch { /* ignore */ }
    throw new Error(`${r.status}: ${msg}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  health: () => get<{ version: string; auth_required: boolean }>("/api/v1/health"),
  traces: (qs: URLSearchParams) => get<Page<TraceRow>>(`/api/v1/traces?${qs}`),
  spans: (id: string) => get<{ items: SpanRow[] }>(`/api/v1/traces/${id}/spans`),
  span: (id: string, sid: string) => get<SpanDetail>(`/api/v1/traces/${id}/spans/${sid}`),
  remove: async (id: string) => { const r = await fetch(`/api/v1/traces/${id}`, { method: "DELETE" }); if (!r.ok) throw new Error(`${r.status}`); },
};
