import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TraceList from "../features/traces/TraceList";
import TraceDetail from "../features/traces/TraceDetail";
import Overview from "../features/dashboard/Overview";
import Settings from "../features/settings/Settings";
import Tools from "../features/tools/Tools";
import ReplayLab from "../features/replay/ReplayLab";
import ComparePage from "../features/compare/ComparePage";
import { facets, mockApi, renderApp, spans, trace } from "./helpers";

const page = (items: unknown[], total = items.length) => ({ total, limit: 25, offset: 0, next_offset: null, items });

describe("TraceList", () => {
  it("shows a loading state, then rows", async () => {
    mockApi({ "/stats/facets": () => facets, "/api/v1/traces": () => page([trace()]) });
    renderApp(<TraceList />);
    expect(screen.getByRole("status")).toHaveTextContent(/loading/i);
    expect(await screen.findByText("research_workflow")).toBeInTheDocument();
    expect(screen.getByText("1 traces")).toBeInTheDocument();
  });

  it("shows an empty state with setup hint", async () => {
    mockApi({ "/stats/facets": () => facets, "/api/v1/traces": () => page([]) });
    renderApp(<TraceList />);
    expect(await screen.findByText("No traces found")).toBeInTheDocument();
    expect(screen.getByText(/@observe/)).toBeInTheDocument();
  });

  it("shows an error state with retry", async () => {
    let fail = true;
    mockApi({ "/stats/facets": () => facets, "/api/v1/traces": () => (fail ? new Response(JSON.stringify({ error: { message: "boom" } }), { status: 500 }) : page([trace()])) });
    renderApp(<TraceList />);
    expect(await screen.findByRole("alert")).toHaveTextContent("boom");
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("research_workflow")).toBeInTheDocument();
  });

  it("sends filters, sorting and pagination to the API", async () => {
    const { calls } = mockApi({ "/stats/facets": () => facets, "/api/v1/traces": () => page([trace()], 80) });
    renderApp(<TraceList />);
    await screen.findByText("research_workflow");
    await userEvent.selectOptions(screen.getByLabelText("Status"), "error");
    await userEvent.selectOptions(screen.getByLabelText("Model"), "m1");
    await userEvent.type(screen.getByLabelText("Search traces"), "abc");
    await waitFor(() => expect(calls.at(-1)!.url).toMatch(/q=abc/));
    const last = calls.filter((c) => c.url.includes("/api/v1/traces?")).at(-1)!.url;
    expect(last).toMatch(/status=error/); expect(last).toMatch(/model=m1/); expect(last).toMatch(/offset=0/);
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(calls.at(-1)!.url).toMatch(/offset=25/));
    await userEvent.click(screen.getByRole("button", { name: /^NAME/i }));
    await waitFor(() => expect(calls.at(-1)!.url).toMatch(/sort=name/));
  });

  it("deletes after confirmation", async () => {
    vi.stubGlobal("confirm", () => true);
    const { calls } = mockApi({ "/stats/facets": () => facets, "$/api/v1/traces/trace00000001": () => new Response(null, { status: 204 }), "/api/v1/traces?": () => page([trace()]) });
    renderApp(<TraceList />);
    await userEvent.click(await screen.findByRole("button", { name: /delete/i }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === "DELETE")).toBe(true));
  });
});

describe("TraceDetail", () => {
  const routes = {
    "/spans/span0000retr": () => ({ ...spans[2], input: { query: "x" }, output: null, events: [],
      error: { type: "ConnectionError", message: "db down", stacktrace: "Traceback (most recent call last)\n  boom" } }),
    "/spans": () => ({ items: spans }),
    "/graph": () => ({ nodes: spans.map((s) => ({ id: s.id, name: s.name, span_type: s.span_type, status: s.status, duration_ms: s.duration_ms, started_at: s.started_at, error_type: s.error_type })),
      edges: [{ source: "span0000root", target: "span0000plan", kind: "parent" }, { source: "span0000root", target: "span0000retr", kind: "parent" }], roots: ["span0000root"], orphan_span_ids: [] }),
    "/timeline": () => ({ trace_id: "t", duration_ms: 1000, items: spans.map((s, i) => ({ id: s.id, parent_span_id: s.parent_span_id, name: s.name, span_type: s.span_type, status: s.status, offset_ms: i * 100, duration_ms: s.duration_ms })) }),
    "$/api/v1/traces/trace00000001": () => trace(),
  };

  it("preselects the failed span and shows its error, stack trace and tool input", async () => {
    mockApi(routes);
    renderApp(<TraceDetail />, { route: "/traces/trace00000001", path: "/traces/:traceId" });
    expect(await screen.findByText("ConnectionError: db down")).toBeInTheDocument();
    expect(screen.getByText(/Traceback \(most recent call last\)/)).toBeInTheDocument();
    expect(screen.getByText(/Tool: vector_search/)).toBeInTheDocument();
    expect(screen.getByText(/"query": "x"/)).toBeInTheDocument();
  });

  it("renders the tree with real parent/child nesting, supports collapse and search", async () => {
    mockApi(routes);
    renderApp(<TraceDetail />, { route: "/traces/trace00000001", path: "/traces/:traceId" });
    const tree = await screen.findByRole("tree");
    const items = within(tree).getAllByRole("treeitem");
    expect(items.map((i) => i.getAttribute("aria-level"))).toEqual(["1", "2", "2"]);
    await userEvent.click(within(tree).getByRole("button", { name: "Collapse" }));
    expect(within(tree).getAllByRole("treeitem")).toHaveLength(1);
    await userEvent.click(within(tree).getByRole("button", { name: "Expand" }));
    await userEvent.type(screen.getByLabelText("Search spans"), "retr");
    expect(within(screen.getByRole("tree")).getAllByRole("treeitem")).toHaveLength(2); // retriever + ancestor
  });

  it("renders graph nodes from observed data and switches to the timeline", async () => {
    mockApi(routes);
    renderApp(<TraceDetail />, { route: "/traces/trace00000001", path: "/traces/:traceId" });
    const canvas = await screen.findByTestId("graph-canvas");
    await waitFor(() => expect(within(canvas).getByText("retriever")).toBeInTheDocument());
    expect(within(canvas).getByText("ConnectionError")).toBeInTheDocument();
    expect(canvas).toHaveTextContent(/observed parent/i);
    await userEvent.click(screen.getByRole("tab", { name: /timeline/i }));
    expect(await screen.findByRole("list", { name: "Timeline" })).toBeInTheDocument();
  });

  it("selecting another span loads its details; keyboard j moves selection", async () => {
    mockApi({ ...routes, "/spans/span0000plan": () => ({ ...spans[1], input: { goal: "plan" }, output: { steps: 2 }, events: [], error: null }) });
    renderApp(<TraceDetail />, { route: "/traces/trace00000001", path: "/traces/:traceId" });
    await screen.findByText("ConnectionError: db down");
    const tree = screen.getByRole("tree");
    await userEvent.click(within(tree).getByText("planner"));
    expect(await screen.findByText(/"steps": 2/)).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => expect(within(tree).getByText("supervisor").closest("[role=treeitem]")).toHaveAttribute("aria-selected", "true"));
  });

  it("shows an error when the trace does not exist", async () => {
    mockApi({ "$/api/v1/traces/missing": () => new Response(JSON.stringify({ error: { message: "Trace not found" } }), { status: 404 }), "/spans": () => ({ items: [] }), "/graph": () => ({}) });
    renderApp(<TraceDetail />, { route: "/traces/missing", path: "/traces/:traceId" });
    expect(await screen.findByRole("alert")).toHaveTextContent("Trace not found");
  });
});

describe("Overview", () => {
  const base = { total: 10, ok: 8, error: 2, running: 0, cancelled: 0, success_rate: 0.8, avg_latency_ms: 120, p50_latency_ms: 100, p95_latency_ms: 450,
    total_tokens: null, cost_usd: null, failure_distribution: [{ error_type: "TimeoutError", count: 2 }], recent: [], failing_spans: [], slowest_spans: [] };
  it("renders persisted statistics and does not invent cost/tokens", async () => {
    mockApi({ "/stats/facets": () => facets, "/stats/overview": () => base });
    renderApp(<Overview />);
    expect(await screen.findByText("80.0%")).toBeInTheDocument();
    expect(screen.getByText("450 ms")).toBeInTheDocument();
    expect(screen.getByText("no pricing configured")).toBeInTheDocument();
    expect(screen.getByText("none reported")).toBeInTheDocument();
    expect(screen.getByText("TimeoutError")).toBeInTheDocument();
  });
  it("shows an empty state when there is no data", async () => {
    mockApi({ "/stats/facets": () => facets, "/stats/overview": () => ({ ...base, total: 0 }) });
    renderApp(<Overview />);
    expect(await screen.findByText(/No executions match/)).toBeInTheDocument();
  });
  it("re-queries when the scope changes", async () => {
    const { calls } = mockApi({ "/stats/facets": () => facets, "/stats/overview": () => base });
    renderApp(<Overview />);
    await screen.findByText("80.0%");
    await userEvent.selectOptions(screen.getByLabelText("Date range"), "24h");
    await waitFor(() => expect(calls.at(-1)!.url).toMatch(/started_after=/));
    await userEvent.selectOptions(screen.getByLabelText("Status filter"), "error");
    await waitFor(() => expect(calls.at(-1)!.url).toMatch(/status=error/));
  });
});

describe("Tools", () => {
  it("lists tools and loads inspector details", async () => {
    mockApi({
      "/stats/facets": () => facets,
      "/stats/tools/detail": () => ({ name: "lookup", observed_input_schema: { city: ["str"] }, schema_note: "Inferred.", last_output: { t: 1 },
        recent_invocations: [], error_history: [{ span_id: "s", trace_id: "trace00000001", error_type: "TimeoutError", error_message: "slow", started_at: "2026-01-01T00:00:00Z" }], trace_ids: ["trace00000001"] }),
      "/stats/tools": () => ({ items: [{ name: "lookup", invocations: 5, errors: 1, success_rate: 0.8, avg_ms: 20, max_ms: 50, last_used: "2026-01-01T00:00:00Z" }] }),
    });
    renderApp(<Tools />);
    await userEvent.click(await screen.findByText("lookup"));
    expect(await screen.findByText("city")).toBeInTheDocument();
    expect(screen.getByText("TimeoutError")).toBeInTheDocument();
  });
  it("shows an empty state", async () => {
    mockApi({ "/stats/facets": () => facets, "/stats/tools": () => ({ items: [] }) });
    renderApp(<Tools />);
    expect(await screen.findByText("No tool calls recorded")).toBeInTheDocument();
  });
});

describe("Settings", () => {
  const settings = { host: "127.0.0.1", port: 7331, data_dir: "/home/u/.tracenest", database: "sqlite", retention_days: null, log_level: "INFO",
    redaction: { enabled: true, keys: ["password", "token"], patterns: [], detect_secrets: true }, max_payload_bytes: 2097152, max_request_bytes: 10485760,
    auth_required: false, external_telemetry: false, url: "http://127.0.0.1:7331" };
  const routes = () => {
    const state = { patched: null as unknown };
    const api = mockApi({
      "/api/v1/settings": (_u, init) => { if (init?.method === "PATCH") { state.patched = JSON.parse(String(init.body)); } return settings; },
      "/api/v1/health": () => ({ status: "ok", version: "0.3.0", pid: 1, schema_revision: "0001", auth_required: false }),
      "/projects/p1/api-keys": (_u, init) => (init?.method === "POST" ? { id: "k1", key: "tn_secretvalue" } : { items: [] }),
      "/api/v1/projects": () => ({ total: 1, limit: 200, offset: 0, items: [{ id: "p1", name: "Default", slug: "default", description: null }] }),
    });
    return { ...api, state };
  };
  it("shows real storage info, SDK instructions and the privacy statement", async () => {
    routes();
    renderApp(<Settings />);
    expect(await screen.findByText("/home/u/.tracenest")).toBeInTheDocument();
    expect(screen.getByText(/never leaves this machine/)).toBeInTheDocument();
    expect(screen.getAllByText(/pip install traceharbor/).length).toBeGreaterThan(0);
  });
  it("persists redaction and retention changes via PATCH", async () => {
    const r = routes();
    renderApp(<Settings />);
    const keys = await screen.findByLabelText("Sensitive keys");
    await userEvent.clear(keys); await userEvent.type(keys, "password, ssn");
    await userEvent.type(screen.getByLabelText("Retention days"), "30");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(r.state.patched).toMatchObject({ retention_days: 30, redaction: { keys: ["password", "ssn"], enabled: true } }));
    expect(await screen.findByText("Saved")).toBeInTheDocument();
  });
  it("shows a newly created API key once", async () => {
    routes();
    renderApp(<Settings />);
    await userEvent.click(await screen.findByRole("button", { name: "Create key" }));
    expect(await screen.findByText("tn_secretvalue")).toBeInTheDocument();
    expect(screen.getByText(/cannot be shown again/)).toBeInTheDocument();
  });
});

describe("ConversationView, Diagnostics, Dataset Link, ReplayLab & ComparePage", () => {
  it("renders conversation bubbles in SpanPanel, toggles raw JSON, and adds to dataset", async () => {
    const calls: unknown[] = [];
    mockApi({
      "/api/v1/datasets/ds1/items": (_u, init) => { calls.push(JSON.parse(String(init?.body))); return { id: "it1", input: {}, expected_output: null, metadata: {} }; },
      "/api/v1/datasets": () => ({ total: 1, limit: 100, offset: 0, items: [{ id: "ds1", project_id: "p1", name: "smoke", version: 1, created_at: "2026-01-01T00:00:00Z", item_count: 1, items: [] }] }),
      "/spans/span0000llm": () => ({
        id: "span0000llm", parent_span_id: null, name: "llm_call", span_type: "llm", status: "ok", duration_ms: 150,
        started_at: "2026-01-01T10:00:00Z", error_type: null, error_message: null,
        attributes: { "llm.model": "m1", "llm.usage.total_tokens": 50 },
        input: { messages: [{ role: "user", content: "Hello agent" }] },
        output: { choices: [{ message: { role: "assistant", content: "Hi human" } }] },
        error: null, events: [],
      }),
      "/spans": () => ({ items: [{ id: "span0000llm", parent_span_id: null, name: "llm_call", span_type: "llm", status: "ok", duration_ms: 150, started_at: "2026-01-01T10:00:00Z", error_type: null, error_message: null, attributes: { "llm.model": "m1", "llm.usage.total_tokens": 50 } }] }),
      "/graph": () => ({ nodes: [{ id: "span0000llm", name: "llm_call", span_type: "llm", status: "ok", duration_ms: 150, started_at: "2026-01-01T10:00:00Z", error_type: null }], edges: [], roots: ["span0000llm"], orphan_span_ids: [] }),
      "$/api/v1/traces/trace00000001": () => trace({ status: "ok", error_count: 0 }),
    });
    renderApp(<TraceDetail />, { route: "/traces/trace00000001", path: "/traces/:traceId" });
    expect(await screen.findByText("Hello agent")).toBeInTheDocument();
    expect(screen.getByText("Hi human")).toBeInTheDocument();
    expect(screen.getByTestId("trace-diagnostics")).toHaveTextContent(/Time split/i);
    expect(screen.getByRole("link", { name: "MD" })).toHaveAttribute("href", expect.stringContaining("format=markdown"));
    expect(screen.getByRole("link", { name: "pytest" })).toHaveAttribute("href", expect.stringContaining("format=pytest"));

    await userEvent.click(screen.getByRole("button", { name: /\+ Dataset/i }));
    expect(await screen.findByRole("dialog", { name: /Add to dataset/i })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Save to Dataset/i }));
    await waitFor(() => expect(calls).toHaveLength(1));
  });

  it("pre-populates ReplayLab from URL params and renders payload diffs", async () => {
    mockApi({
      "/api/v1/traces?limit=50": () => ({ total: 1, limit: 50, offset: 0, items: [trace()] }),
      "/api/v1/traces/trace00000001/spans": () => ({ items: spans }),
      "/api/v1/replays/rep1/diff": () => ({
        replay_id: "rep1", source_trace_id: "trace00000001", mode: "branch", replay_trace_id: "branch001",
        spans: [{ source_span_id: "span0000retr", branch_span_id: "br_s1", name: "retriever", span_type: "tool", orig_status: "error", orig_duration_ms: 300, orig_error_type: "ConnectionError", branch_status: "error", branch_duration_ms: 300, branch_error_type: "ConnectionError", input_changed: false, output_changed: true, override_applied: true, orig_output: null, branch_output: { ok: true }, output_diff: ["-null", "+{", '+  "ok": true', "+}"] }],
      }),
      "/api/v1/replays/rep1": () => ({
        id: "rep1", source_trace_id: "trace00000001", mode: "branch", status: "completed", configuration: {},
        replay_trace_id: "branch001", result: { safety_notice: "BRANCH REPLAY", warnings: [], source_trace: { id: "trace00000001", name: "research_workflow", status: "error" } },
        error_message: null, created_at: "2026-01-01T10:00:00Z", completed_at: "2026-01-01T10:00:01Z",
      }),
      "/api/v1/replays": (_u, init) => init?.method === "POST"
        ? { id: "rep1", source_trace_id: "trace00000001", mode: "branch", status: "completed", configuration: {}, replay_trace_id: "branch001", result: {}, error_message: null, created_at: "2026-01-01T10:00:00Z", completed_at: "2026-01-01T10:00:01Z" }
        : { total: 0, limit: 50, offset: 0, items: [] },
    });
    renderApp(<ReplayLab />, { route: "/replay?traceId=trace00000001&spanId=span0000retr&mode=branch", path: "/replay" });
    expect(await screen.findByDisplayValue("trace00000001")).toBeInTheDocument();
    expect(screen.getByDisplayValue("span0000retr")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Run Replay/i }));
    expect(await screen.findByText(/output changed/i)).toBeInTheDocument();
    await userEvent.click(screen.getByText("retriever").closest("button")!);
    expect(await screen.findByText(/Output Diff/i)).toBeInTheDocument();
  });

  it("renders ComparePage metrics and expandable diff", async () => {
    mockApi({
      "/stats/facets": () => facets,
      "/api/v1/traces/compare": () => ({
        trace_a: trace({ id: "t_a", name: "run_a", duration_ms: 400 }),
        trace_b: trace({ id: "t_b", name: "run_b", duration_ms: 650, status: "ok", error_count: 0 }),
        summary: { duration_delta_ms: 250, span_count_delta: 0, error_count_delta: -1, token_delta: 40, cost_delta_usd: null, matched_spans: 1, changed_spans: 1, only_a_spans: 0, only_b_spans: 0 },
        spans: [{ match_type: "matched", name: "supervisor", span_type: "agent", span_a: { id: "sa", name: "supervisor", span_type: "agent", status: "error", duration_ms: 400, error_type: "Err", error_message: "bad", model: null, total_tokens: 10 }, span_b: { id: "sb", name: "supervisor", span_type: "agent", status: "ok", duration_ms: 650, error_type: null, error_message: null, model: null, total_tokens: 50 }, status_changed: true, error_changed: true, input_changed: false, output_changed: true, duration_delta_ms: 250, a_input: null, b_input: null, a_output: { ans: "no" }, b_output: { ans: "yes" }, input_diff: [], output_diff: ['-  "ans": "no"', '+  "ans": "yes"'] }],
      }),
      "/api/v1/traces?": () => ({ total: 2, limit: 50, offset: 0, items: [trace({ id: "t_a", name: "run_a" }), trace({ id: "t_b", name: "run_b" })] }),
    });
    renderApp(<ComparePage />, { route: "/compare?a=t_a&b=t_b", path: "/compare" });
    expect(await screen.findByText("Changed spans")).toBeInTheDocument();
    expect(screen.getByText(/status: error → ok/i)).toBeInTheDocument();
    await userEvent.click(screen.getByText("supervisor").closest("button")!);
    expect(await screen.findByText(/Output Diff/i)).toBeInTheDocument();
  });
});
