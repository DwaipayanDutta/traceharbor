export interface TraceRow {
  id: string; name: string; project: string | null; environment: string | null; status: string;
  started_at: string; ended_at: string | null; duration_ms: number | null; span_count: number;
  error_count: number; total_tokens: number | null; cost_usd: number | null; tags: string[];
  metadata: Record<string, unknown>;
}
export interface Page<T> { total: number; limit: number; offset: number; next_offset?: number | null; items: T[] }
export interface SpanRow {
  id: string; parent_span_id: string | null; name: string; span_type: string; status: string;
  duration_ms: number | null; started_at: string; error_type: string | null; error_message: string | null;
  attributes: Record<string, unknown>;
}
export interface SpanDetail extends SpanRow {
  input: unknown; output: unknown; error: { type?: string; message?: string; stacktrace?: string } | null;
  events: { type: string; payload: unknown; timestamp: string }[];
}
export interface GraphNode { id: string; name: string; span_type: string; status: string; duration_ms: number | null; started_at: string; error_type: string | null }
export interface GraphEdge { source: string; target: string; kind: "parent" | "link" }
export interface Graph { nodes: GraphNode[]; edges: GraphEdge[]; roots: string[]; orphan_span_ids: string[] }
export interface TimelineItem { id: string; parent_span_id: string | null; name: string; span_type: string; status: string; offset_ms: number; duration_ms: number | null }
export interface Timeline { trace_id: string; duration_ms: number | null; items: TimelineItem[] }

export interface Overview {
  total: number; ok: number; error: number; running: number; cancelled: number; success_rate: number | null;
  avg_latency_ms: number | null; p50_latency_ms: number | null; p95_latency_ms: number | null;
  total_tokens: number | null; cost_usd: number | null;
  failure_distribution: { error_type: string; count: number }[];
  recent: { id: string; name: string; status: string; started_at: string; duration_ms: number | null; project: string; environment: string | null; error_count: number }[];
  failing_spans: { name: string; span_type: string; runs: number; errors: number }[];
  slowest_spans: { name: string; span_type: string; count: number; avg_ms: number; max_ms: number }[];
}
export interface SeriesPoint { bucket: string; total: number; errors: number; avg_ms: number | null; p50_ms: number | null; p95_ms: number | null }
export interface ToolRow { name: string; invocations: number; errors: number; success_rate: number | null; avg_ms: number | null; max_ms: number | null; last_used: string | null }
export interface ToolDetail {
  name: string; observed_input_schema: Record<string, string[]>; schema_note: string; last_output: unknown;
  recent_invocations: { span_id: string; trace_id: string; status: string; duration_ms: number | null; started_at: string }[];
  error_history: { span_id: string; trace_id: string; error_type: string | null; error_message: string | null; started_at: string }[];
  trace_ids: string[];
}
export interface ModelRow { model: string; calls: number; prompt_tokens: number | null; completion_tokens: number | null; total_tokens: number | null; cost_usd: number | null; avg_ms: number | null }
export interface AgentRow { name: string; runs: number; errors: number; avg_ms: number | null; max_ms: number | null }
export interface Facets { models: string[]; tools: string[]; agents: string[]; tags: string[]; environments: string[]; projects: string[] }
export interface Health { status: string; version: string; pid: number; schema_revision: string | null; auth_required: boolean }
export interface ServerSettings {
  host: string; port: number; data_dir: string; database: string; retention_days: number | null; log_level: string;
  redaction: { enabled: boolean; keys: string[]; patterns: string[]; detect_secrets: boolean };
  max_payload_bytes: number; max_request_bytes: number; auth_required: boolean; external_telemetry: boolean; url: string;
}
export interface Project { id: string; name: string; slug: string; description: string | null }
export interface ApiKeyRow { id: string; label: string | null; scopes: string[]; created_at: string; revoked_at: string | null }

// Evaluation
export interface EvaluationOut {
  id: string; project_id: string; name: string; evaluator_type: string;
  configuration: Record<string, unknown>; created_at: string;
}
export interface DatasetItemOut {
  id: string; input: unknown; expected_output: unknown; metadata: Record<string, unknown>;
}
export interface DatasetOut {
  id: string; project_id: string; name: string; version: number;
  created_at: string; item_count: number; items: DatasetItemOut[];
}
export interface EvaluationResultOut {
  id: string; evaluation_id: string; evaluator_name: string; evaluator_type: string;
  trace_id: string | null; dataset_item_id: string | null;
  score: number | null; passed: boolean; reason: string;
  details: Record<string, unknown>; created_at: string;
}
export interface ExperimentSummary {
  total_results: number; pass_count: number; fail_count: number;
  avg_score: number | null;
  by_evaluator: Record<string, { name: string; type: string; count: number; pass_rate: number; avg_score: number | null }>;
}
export interface ExperimentOut {
  id: string; dataset_id: string; name: string;
  configuration: Record<string, unknown>; status: string;
  created_at: string; results: EvaluationResultOut[]; summary: ExperimentSummary | null;
}

// Replay
export interface ReplayOut {
  id: string; source_trace_id: string; mode: string; status: string;
  configuration: Record<string, unknown>; replay_trace_id: string | null;
  result: Record<string, unknown> | null; error_message: string | null;
  created_at: string; completed_at: string | null;
}
export interface SpanDiff {
  source_span_id: string; branch_span_id: string; name: string; span_type: string;
  orig_status: string | null; orig_duration_ms: number | null; orig_error_type: string | null;
  branch_status: string | null; branch_duration_ms: number | null; branch_error_type: string | null;
  input_changed: boolean; output_changed: boolean; override_applied: boolean;
  orig_input?: unknown; branch_input?: unknown; orig_output?: unknown; branch_output?: unknown;
  input_diff?: string[]; output_diff?: string[];
}
export interface ReplayDiff {
  replay_id: string; source_trace_id: string; mode: string;
  replay_trace_id: string | null; spans: SpanDiff[];
}

// Diagnostics & Compare
export interface DiagnosticAlert {
  severity: "error" | "warn" | "info";
  code: string;
  message: string;
  span_id: string | null;
}
export interface TraceDiagnostics {
  trace_id: string;
  span_count: number;
  time_breakdown: {
    trace_duration_ms: number | null;
    llm_ms: number;
    tool_ms: number;
    retriever_ms: number;
    other_ms: number;
    orchestration_ms: number;
    llm_pct: number;
    tool_pct: number;
    retriever_pct: number;
    other_pct: number;
    orchestration_pct: number;
  };
  slowest_span: { span_id: string; name: string; span_type: string; duration_ms: number | null; share_pct: number | null } | null;
  top_token_span: { span_id: string; name: string; span_type: string; total_tokens: number; share_pct: number | null } | null;
  failure_origin: { span_id: string; name: string; span_type: string; error_type: string | null; error_message: string | null } | null;
  loops: { name: string; span_type: string; count: number; identical_input_count: number; kind: string; span_ids: string[] }[];
  orphan_count: number;
  alerts: DiagnosticAlert[];
}
export interface SpanCompareBrief {
  id: string; name: string; span_type: string; status: string;
  duration_ms: number | null; error_type: string | null; error_message: string | null;
  model: string | null; total_tokens: number | null;
}
export interface SpanComparisonRow {
  match_type: "matched" | "only_a" | "only_b";
  name: string;
  span_type: string;
  span_a: SpanCompareBrief | null;
  span_b: SpanCompareBrief | null;
  status_changed: boolean;
  error_changed: boolean;
  input_changed: boolean;
  output_changed: boolean;
  duration_delta_ms: number | null;
  a_input: unknown;
  b_input: unknown;
  a_output: unknown;
  b_output: unknown;
  input_diff: string[];
  output_diff: string[];
}
export interface TraceComparison {
  trace_a: TraceRow;
  trace_b: TraceRow;
  summary: {
    duration_delta_ms: number | null;
    span_count_delta: number;
    error_count_delta: number;
    token_delta: number | null;
    cost_delta_usd: number | null;
    matched_spans: number;
    changed_spans: number;
    only_a_spans: number;
    only_b_spans: number;
  };
  spans: SpanComparisonRow[];
}
