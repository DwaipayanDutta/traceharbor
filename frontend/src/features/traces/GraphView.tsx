import { memo, useEffect, useMemo, useState } from "react";
import { Background, Controls, Handle, MarkerType, MiniMap, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { Graph, GraphNode } from "../../types";
import { defaultCollapsed, layoutGraph } from "../../lib/graphLayout";
import { fmtMs } from "../../lib/format";
import { statusColor } from "../../components/ui";

interface NodeData extends Record<string, unknown> {
  node: GraphNode; hasChildren: boolean; collapsed: boolean; hidden: number; slow: boolean; dim: boolean; onToggle: (id: string) => void;
}

const SpanNode = memo(({ data, selected }: NodeProps<Node<NodeData>>) => {
  const n = data.node;
  return (
    <div className={`w-[220px] rounded-md border bg-panel px-2.5 py-1.5 shadow-sm ${selected ? "ring-2 ring-accent" : ""} ${data.dim ? "opacity-30" : ""}`}
      style={{ borderColor: n.status === "error" ? "rgb(var(--err))" : "rgb(var(--line))", borderLeft: `4px solid ${statusColor(n.status)}` }}>
      <Handle type="target" position={Position.Left} className="!h-1.5 !w-1.5 !bg-muted" />
      <div className="flex items-center gap-1">
        <div className="min-w-0 flex-1 truncate font-medium" title={n.name}>{n.name}</div>
        {data.hasChildren && (
          <button aria-label={data.collapsed ? "Expand node" : "Collapse node"} className="nodrag text-muted hover:text-fg" onClick={(e) => { e.stopPropagation(); data.onToggle(n.id); }}>
            {data.collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
          </button>
        )}
      </div>
      <div className="flex justify-between text-[11px] text-muted">
        <span>{n.span_type}{data.collapsed ? ` · +${data.hidden}` : ""}</span>
        <span className={data.slow ? "font-semibold text-warn" : ""}>{fmtMs(n.duration_ms)}</span>
      </div>
      {n.status === "error" && n.error_type && <div className="truncate text-[11px] text-err">{n.error_type}</div>}
      <Handle type="source" position={Position.Right} className="!h-1.5 !w-1.5 !bg-muted" />
    </div>
  );
});
SpanNode.displayName = "SpanNode";
const nodeTypes = { span: SpanNode };

export default function GraphView({ graph, selected, onSelect, search, slowMs, traceId }: {
  graph: Graph; selected: string | null; onSelect: (id: string) => void; search: string; slowMs: number; traceId: string;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => defaultCollapsed(graph));
  useEffect(() => { setCollapsed(defaultCollapsed(graph)); }, [traceId]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (id: string) => setCollapsed((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });

  const { nodes, edges } = useMemo(() => {
    const lay = layoutGraph(graph, collapsed);
    const byId = new Map(graph.nodes.map((n) => [n.id, n]));
    const needle = search.trim().toLowerCase();
    const ns: Node<NodeData>[] = lay.nodes.map((l) => {
      const n = byId.get(l.id)!;
      return {
        id: l.id, type: "span", position: { x: l.x, y: l.y }, selected: l.id === selected, draggable: false,
        data: { node: n, hasChildren: l.hasChildren, collapsed: l.collapsed, hidden: l.hiddenDescendants,
          slow: slowMs > 0 && (n.duration_ms ?? 0) >= slowMs, onToggle: toggle,
          dim: !!needle && !(n.name.toLowerCase().includes(needle) || n.span_type.toLowerCase().includes(needle)) },
      };
    });
    const es: Edge[] = lay.edges.map((e) => ({
      id: `${e.kind}:${e.source}>${e.target}`, source: e.source, target: e.target, animated: false,
      style: e.kind === "link" ? { strokeDasharray: "5 4", stroke: "rgb(var(--accent))" } : undefined,
      label: e.kind === "link" ? "link" : undefined, markerEnd: { type: MarkerType.ArrowClosed },
    }));
    return { nodes: ns, edges: es };
  }, [graph, collapsed, selected, search, slowMs]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="flex h-full min-h-[380px] w-full flex-col" data-testid="graph-canvas">
      <div className="min-h-0 flex-1">
        <ReactFlow key={traceId} nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView minZoom={0.1} maxZoom={1.8}
          nodesConnectable={false} elementsSelectable onNodeClick={(_, n) => onSelect(n.id)} proOptions={{ hideAttribution: true }}>
          <Background gap={20} />
          <Controls showInteractive={false} />
          {nodes.length > 8 && <MiniMap pannable zoomable nodeColor={(n) => statusColor((n.data as NodeData).node.status)} />}
        </ReactFlow>
      </div>
      <div className="px-2 py-1 text-[11px] text-muted">Edges are observed parent→child relationships{graph.edges.some((e) => e.kind === "link") ? " (dashed = explicit span links)" : ""} only.</div>
    </div>
  );
}
