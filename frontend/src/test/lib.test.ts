import { describe, expect, it } from "vitest";
import { defaultCollapsed, layoutGraph } from "../lib/graphLayout";
import { fmtMs, fmtPct, fmtUsd, rangeStart } from "../lib/format";
import { buildRows } from "../features/traces/SpanTree";
import type { Graph, SpanRow } from "../types";

const node = (id: string) => ({ id, name: id, span_type: "custom", status: "ok", duration_ms: 1, started_at: "", error_type: null });
const graph: Graph = {
  nodes: ["a", "b", "c", "d", "orphan"].map(node),
  edges: [{ source: "a", target: "b", kind: "parent" }, { source: "a", target: "c", kind: "parent" }, { source: "c", target: "d", kind: "parent" },
    { source: "b", target: "d", kind: "link" }],
  roots: ["a"], orphan_span_ids: ["orphan"],
};

describe("layoutGraph", () => {
  it("places every node once, depth on x, and keeps only observed edges", () => {
    const { nodes, edges } = layoutGraph(graph, new Set());
    expect(nodes.map((n) => n.id).sort()).toEqual(["a", "b", "c", "d", "orphan"]);
    expect(nodes.find((n) => n.id === "a")!.x).toBe(0);
    expect(nodes.find((n) => n.id === "d")!.x).toBe(540);
    expect(edges).toHaveLength(4);
    expect(edges.filter((e) => e.kind === "parent")).toHaveLength(3); // no inferred edges
  });
  it("collapsing hides descendants and edges touching them", () => {
    const { nodes, edges } = layoutGraph(graph, new Set(["c"]));
    expect(nodes.map((n) => n.id)).not.toContain("d");
    expect(nodes.find((n) => n.id === "c")).toMatchObject({ collapsed: true, hiddenDescendants: 1 });
    expect(edges.some((e) => e.target === "d")).toBe(false);
  });
  it("only auto-collapses very large traces", () => {
    expect(defaultCollapsed(graph).size).toBe(0);
    const big: Graph = { nodes: Array.from({ length: 300 }, (_, i) => node(`n${i}`)), roots: ["n0"], orphan_span_ids: [],
      edges: Array.from({ length: 299 }, (_, i) => ({ source: `n${i}`, target: `n${i + 1}`, kind: "parent" as const })) };
    expect(defaultCollapsed(big).size).toBeGreaterThan(0);
  });
});

describe("buildRows", () => {
  const sp = (id: string, parent: string | null, name: string): SpanRow => ({ id, parent_span_id: parent, name, span_type: "x", status: "ok", duration_ms: 1, started_at: "", error_type: null, error_message: null, attributes: {} });
  const spans = [sp("1", null, "root"), sp("2", "1", "child"), sp("3", "2", "grandchild"), sp("4", "missing", "orphan")];
  it("nests by depth and treats unseen parents as roots", () => {
    expect(buildRows(spans, new Set(), "").map((r) => [r.span.name, r.depth])).toEqual([["root", 0], ["child", 1], ["grandchild", 2], ["orphan", 0]]);
  });
  it("collapses and searches (keeping ancestors)", () => {
    expect(buildRows(spans, new Set(["1"]), "").map((r) => r.span.name)).toEqual(["root", "orphan"]);
    expect(buildRows(spans, new Set(), "grand").map((r) => r.span.name)).toEqual(["root", "child", "grandchild"]);
  });
});

describe("format", () => {
  it("formats missing values as dashes, never zeros", () => {
    expect(fmtMs(null)).toBe("-"); expect(fmtPct(undefined)).toBe("-"); expect(fmtUsd(null)).toBe("-");
  });
  it("formats durations", () => { expect(fmtMs(1500)).toBe("1.50 s"); expect(fmtMs(250)).toBe("250 ms"); });
  it("range start is stable within a minute", () => {
    const now = Date.parse("2026-01-01T10:00:30Z");
    expect(rangeStart("1h", now)).toBe(rangeStart("1h", now + 20000));
    expect(rangeStart("all")).toBeUndefined();
  });
});
