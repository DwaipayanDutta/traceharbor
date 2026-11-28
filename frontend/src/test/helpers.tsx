import { ReactElement } from "react";
import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { ScopeProvider } from "../hooks/useApp";

export type Handler = (url: string, init?: RequestInit) => unknown | Promise<unknown>;

/** Install a fetch mock. Unmatched URLs return 404 so tests fail loudly. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    // Keys: substring match (longest wins); a leading "$" means exact path match (query ignored).
    const path = url.split("?")[0];
    const key = Object.keys(routes).sort((a, b) => b.length - a.length)
      .find((k) => (k.startsWith("$") ? path === k.slice(1) : url.includes(k)));
    if (!key) return new Response(JSON.stringify({ error: { message: `no mock for ${url}` } }), { status: 404 });
    const out = await routes[key](url, init);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  vi.stubGlobal("fetch", fn);
  return { calls, fn };
}

export function renderApp(ui: ReactElement, { route = "/", path = "*" } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[route]}><ScopeProvider><Routes><Route path={path} element={ui} /></Routes></ScopeProvider></MemoryRouter>
    </QueryClientProvider>,
  );
}

export const facets = { models: ["m1"], tools: ["lookup"], agents: ["planner"], tags: ["prod"], environments: ["dev"], projects: ["default"] };
export const trace = (over: Record<string, unknown> = {}) => ({
  id: "trace00000001", name: "research_workflow", project: "default", environment: "dev", status: "error",
  started_at: "2026-01-01T10:00:00Z", ended_at: "2026-01-01T10:00:01Z", duration_ms: 1000, span_count: 3, error_count: 1,
  total_tokens: 15, cost_usd: null, tags: [], metadata: {}, ...over,
});
export const spans = [
  { id: "span0000root", parent_span_id: null, name: "supervisor", span_type: "agent", status: "error", duration_ms: 1000, started_at: "2026-01-01T10:00:00Z", error_type: null, error_message: null, attributes: {} },
  { id: "span0000plan", parent_span_id: "span0000root", name: "planner", span_type: "agent", status: "ok", duration_ms: 200, started_at: "2026-01-01T10:00:00.1Z", error_type: null, error_message: null, attributes: {} },
  { id: "span0000retr", parent_span_id: "span0000root", name: "retriever", span_type: "tool", status: "error", duration_ms: 300, started_at: "2026-01-01T10:00:00.3Z", error_type: "ConnectionError", error_message: "db down", attributes: { "tool.name": "vector_search" } },
];
