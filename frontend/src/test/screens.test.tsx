import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TraceList from "../features/traces/TraceList";
import TraceDetail from "../features/traces/TraceDetail";
import Overview from "../features/dashboard/Overview";
import Settings from "../features/settings/Settings";
import Tools from "../features/tools/Tools";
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
