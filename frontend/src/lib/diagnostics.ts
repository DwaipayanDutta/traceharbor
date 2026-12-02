import type { DiagnosticAlert, SpanRow, TraceDiagnostics, TraceRow } from "../types";

const LLM_TYPES = new Set(["llm", "model", "chat", "completion"]);
const TOOL_TYPES = new Set(["tool", "tool_call"]);
const RETRIEVER_TYPES = new Set(["retriever", "retrieval"]);
const STALE_MS = 60 * 60 * 1000;

function categoryOf(sp: SpanRow): "llm" | "tool" | "retriever" | "other" {
  const st = (sp.span_type || "").toLowerCase();
  const attrs = sp.attributes || {};
  if (LLM_TYPES.has(st) || "llm.model" in attrs) return "llm";
  if (TOOL_TYPES.has(st) || "tool.name" in attrs) return "tool";
  if (RETRIEVER_TYPES.has(st)) return "retriever";
  return "other";
}

export function analyzeTraceSpans(trace: TraceRow, spans: SpanRow[], nowMs = Date.now()): TraceDiagnostics {
  const ids = new Set(spans.map((s) => s.id));
  const childrenMap = new Map<string | null, SpanRow[]>();
  for (const sp of spans) {
    const parent = sp.parent_span_id && ids.has(sp.parent_span_id) ? sp.parent_span_id : null;
    childrenMap.set(parent, [...(childrenMap.get(parent) ?? []), sp]);
  }

  let llmMs = 0;
  let toolMs = 0;
  let retrieverMs = 0;
  let otherLeafMs = 0;

  for (const sp of spans) {
    const dur = sp.duration_ms ?? 0;
    const cat = categoryOf(sp);
    if (cat === "llm") llmMs += dur;
    else if (cat === "tool") toolMs += dur;
    else if (cat === "retriever") retrieverMs += dur;
    else if (!(childrenMap.get(sp.id)?.length)) otherLeafMs += dur;
  }

  const traceDur = trace.duration_ms ?? 0;
  const activeMs = llmMs + toolMs + retrieverMs + otherLeafMs;
  const orchestrationMs = traceDur > 0 ? Math.max(0, traceDur - activeMs) : 0;
  const denom = traceDur > 0 || activeMs > 0 ? Math.max(traceDur, activeMs, 1) : 0;
  const pct = (v: number) => (denom > 0 ? Math.round((v / denom) * 1000) / 10 : 0);

  const candidates = spans.filter((s) => !(childrenMap.get(s.id)?.length));
  const leafOrAll = candidates.length > 0 ? candidates : spans;
  const withDur = leafOrAll.filter((s) => s.duration_ms != null);
  let slowest_span: TraceDiagnostics["slowest_span"] = null;
  if (withDur.length > 0) {
    const top = withDur.reduce((a, b) => ((b.duration_ms ?? 0) > (a.duration_ms ?? 0) ? b : a));
    slowest_span = {
      span_id: top.id,
      name: top.name,
      span_type: top.span_type,
      duration_ms: top.duration_ms,
      share_pct: denom > 0 ? Math.round(((top.duration_ms ?? 0) / denom) * 1000) / 10 : null,
    };
  }

  const tokenSpans = spans
    .map((s) => ({ sp: s, tok: s.attributes?.["llm.usage.total_tokens"] }))
    .filter((x): x is { sp: SpanRow; tok: number } => typeof x.tok === "number");
  let top_token_span: TraceDiagnostics["top_token_span"] = null;
  if (tokenSpans.length > 0) {
    const totalTok = tokenSpans.reduce((acc, x) => acc + x.tok, 0);
    const best = tokenSpans.reduce((a, b) => (b.tok > a.tok ? b : a));
    top_token_span = {
      span_id: best.sp.id,
      name: best.sp.name,
      span_type: best.sp.span_type,
      total_tokens: best.tok,
      share_pct: totalTok > 0 ? Math.round((best.tok / totalTok) * 1000) / 10 : null,
    };
  }

  const errorSpans = spans.filter((s) => s.status === "error");
  const failedParents = new Set(errorSpans.map((s) => s.parent_span_id).filter((p): p is string => !!p && ids.has(p)));
  const origin = errorSpans.find((s) => !failedParents.has(s.id)) ?? errorSpans[0];
  const failure_origin: TraceDiagnostics["failure_origin"] = origin
    ? { span_id: origin.id, name: origin.name, span_type: origin.span_type, error_type: origin.error_type, error_message: origin.error_message }
    : null;

  const grouped = new Map<string, SpanRow[]>();
  for (const sp of spans) {
    const k = `${sp.span_type}\0${sp.name}`;
    grouped.set(k, [...(grouped.get(k) ?? []), sp]);
  }
  const loops: TraceDiagnostics["loops"] = [];
  const alerts: DiagnosticAlert[] = [];

  for (const grp of grouped.values()) {
    if (grp.length < 3) continue;
    const cat = categoryOf(grp[0]);
    const threshold = cat === "other" ? 5 : 3;
    if (grp.length >= threshold) {
      loops.push({
        name: grp[0].name,
        span_type: grp[0].span_type,
        count: grp.length,
        identical_input_count: 0,
        kind: "repeated_calls",
        span_ids: grp.slice(0, 20).map((s) => s.id),
      });
      alerts.push({
        severity: "warn",
        code: "repeated_calls",
        message: `Repeated calls: ${grp[0].name} (${grp[0].span_type}) ran ${grp.length}×`,
        span_id: grp[0].id,
      });
    }
  }

  const orphans = spans.filter((s) => s.parent_span_id && !ids.has(s.parent_span_id));
  if (orphans.length > 0) {
    alerts.push({
      severity: "warn",
      code: "orphan_spans",
      message: `${orphans.length} span(s) reference a parent that was never recorded`,
      span_id: orphans[0].id,
    });
  }

  const startedMs = Date.parse(trace.started_at);
  if (trace.status === "running" && Number.isFinite(startedMs) && nowMs - startedMs > STALE_MS) {
    alerts.push({
      severity: "warn",
      code: "stale_running",
      message: "Trace has been running for over 1 hour (missing trace.end?)",
      span_id: null,
    });
  }

  if (failure_origin) {
    alerts.unshift({
      severity: "error",
      code: "failure_origin",
      message: `Failure origin: ${failure_origin.name} (${failure_origin.error_type ?? "Error"})`,
      span_id: failure_origin.span_id,
    });
  }

  return {
    trace_id: trace.id,
    span_count: spans.length,
    time_breakdown: {
      trace_duration_ms: trace.duration_ms,
      llm_ms: Math.round(llmMs * 1000) / 1000,
      tool_ms: Math.round(toolMs * 1000) / 1000,
      retriever_ms: Math.round(retrieverMs * 1000) / 1000,
      other_ms: Math.round(otherLeafMs * 1000) / 1000,
      orchestration_ms: Math.round(orchestrationMs * 1000) / 1000,
      llm_pct: pct(llmMs),
      tool_pct: pct(toolMs),
      retriever_pct: pct(retrieverMs),
      other_pct: pct(otherLeafMs),
      orchestration_pct: pct(orchestrationMs),
    },
    slowest_span,
    top_token_span,
    failure_origin,
    loops,
    orphan_count: orphans.length,
    alerts,
  };
}
