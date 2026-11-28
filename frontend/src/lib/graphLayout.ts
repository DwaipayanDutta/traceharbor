import type { Graph } from "../types";

export interface LaidOut { id: string; x: number; y: number; hasChildren: boolean; collapsed: boolean; hiddenDescendants: number }
export interface LayoutEdge { source: string; target: string; kind: "parent" | "link" }

const X_GAP = 270;
const Y_GAP = 84;

/**
 * Tidy-tree layout over the *observed* parent/child edges only.
 * `collapsed` hides descendants; link edges are drawn only between visible nodes.
 */
export function layoutGraph(graph: Graph, collapsed: Set<string>): { nodes: LaidOut[]; edges: LayoutEdge[] } {
  const children = new Map<string, string[]>();
  const hasParent = new Set<string>();
  const ids = new Set(graph.nodes.map((n) => n.id));
  for (const e of graph.edges) {
    if (e.kind !== "parent" || !ids.has(e.source) || !ids.has(e.target)) continue;
    children.set(e.source, [...(children.get(e.source) ?? []), e.target]);
    hasParent.add(e.target);
  }
  // Roots are spans with no observed parent (includes orphans whose parent was never seen).
  const roots = graph.nodes.filter((n) => !hasParent.has(n.id)).map((n) => n.id);
  const count = (id: string, seen = new Set<string>()): number => {
    if (seen.has(id)) return 0;
    seen.add(id);
    return (children.get(id) ?? []).reduce((a, c) => a + 1 + count(c, seen), 0);
  };

  const out: LaidOut[] = [];
  const visible = new Set<string>();
  let row = 0;
  const place = (id: string, depth: number, seen: Set<string>): number => {
    if (seen.has(id)) return row;
    seen.add(id);
    visible.add(id);
    const kids = children.get(id) ?? [];
    const isCollapsed = collapsed.has(id) && kids.length > 0;
    let y: number;
    if (kids.length === 0 || isCollapsed) {
      y = row++ * Y_GAP;
    } else {
      const ys = kids.filter((k) => !seen.has(k)).map((k) => place(k, depth + 1, seen));
      y = ys.length ? (ys[0] + ys[ys.length - 1]) / 2 : row++ * Y_GAP;
    }
    out.push({ id, x: depth * X_GAP, y, hasChildren: kids.length > 0, collapsed: isCollapsed, hiddenDescendants: isCollapsed ? count(id) : 0 });
    return y;
  };
  const seen = new Set<string>();
  for (const r of roots) place(r, 0, seen);
  const edges = graph.edges.filter((e) => visible.has(e.source) && visible.has(e.target));
  return { nodes: out, edges };
}

/** Default collapse set for very large traces: collapse everything below `depth`. */
export function defaultCollapsed(graph: Graph, limit = 250, depth = 2): Set<string> {
  if (graph.nodes.length <= limit) return new Set();
  const children = new Map<string, string[]>();
  for (const e of graph.edges) if (e.kind === "parent") children.set(e.source, [...(children.get(e.source) ?? []), e.target]);
  const res = new Set<string>();
  const walk = (id: string, d: number, seen: Set<string>) => {
    if (seen.has(id)) return;
    seen.add(id);
    if (d >= depth && (children.get(id) ?? []).length) res.add(id);
    (children.get(id) ?? []).forEach((c) => walk(c, d + 1, seen));
  };
  const seen = new Set<string>();
  graph.roots.forEach((r) => walk(r, 0, seen));
  return res;
}
