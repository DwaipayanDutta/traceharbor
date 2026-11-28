import { useMemo, useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { SpanRow } from "../../types";
import { fmtMs } from "../../lib/format";
import { statusColor } from "../../components/ui";

export interface Row { span: SpanRow; depth: number; hasChildren: boolean; collapsed: boolean }

/** Flatten the observed parent/child structure into visible rows (respecting collapse + search). */
export function buildRows(spans: SpanRow[], collapsed: Set<string>, search: string): Row[] {
  const ids = new Set(spans.map((s) => s.id));
  const kids = new Map<string | null, SpanRow[]>();
  for (const s of spans) {
    const k = s.parent_span_id && ids.has(s.parent_span_id) ? s.parent_span_id : null;
    kids.set(k, [...(kids.get(k) ?? []), s]);
  }
  const needle = search.trim().toLowerCase();
  const matches = (s: SpanRow) => s.name.toLowerCase().includes(needle) || s.span_type.toLowerCase().includes(needle);
  const keep = new Set<string>();
  if (needle) {
    const parent = new Map(spans.map((s) => [s.id, s.parent_span_id]));
    for (const s of spans) if (matches(s)) for (let id: string | null | undefined = s.id; id && !keep.has(id); id = parent.get(id)) keep.add(id);
  }
  const rows: Row[] = [];
  const walk = (parent: string | null, depth: number, seen: Set<string>) => {
    for (const s of kids.get(parent) ?? []) {
      if (seen.has(s.id) || (needle && !keep.has(s.id))) continue;
      seen.add(s.id);
      const c = kids.get(s.id) ?? [];
      const isCollapsed = !needle && collapsed.has(s.id) && c.length > 0;
      rows.push({ span: s, depth, hasChildren: c.length > 0, collapsed: isCollapsed });
      if (!isCollapsed) walk(s.id, depth + 1, seen);
    }
  };
  walk(null, 0, new Set());
  return rows;
}

const VIRTUALIZE_ABOVE = 200;

export default function SpanTree({ rows, selected, onSelect, onToggle, slowMs }: {
  rows: Row[]; selected: string | null; onSelect: (id: string) => void; onToggle: (id: string) => void; slowMs: number;
}) {
  const parentRef = useRef<HTMLDivElement>(null);
  const virtual = rows.length > VIRTUALIZE_ABOVE;
  const v = useVirtualizer({ count: rows.length, getScrollElement: () => parentRef.current, estimateSize: () => 30, overscan: 12, enabled: virtual });
  const renderRow = (r: Row, style?: React.CSSProperties) => (
    <div key={r.span.id} role="treeitem" aria-selected={selected === r.span.id} aria-level={r.depth + 1} style={style}
      className={`flex h-[30px] cursor-pointer items-center gap-1 rounded px-1 ${selected === r.span.id ? "bg-accent/20" : "hover:bg-raised"}`}
      onClick={() => onSelect(r.span.id)}>
      <span style={{ width: r.depth * 14 }} className="shrink-0" />
      {r.hasChildren ? (
        <button aria-label={r.collapsed ? "Expand" : "Collapse"} className="text-muted hover:text-fg" onClick={(e) => { e.stopPropagation(); onToggle(r.span.id); }}>
          {r.collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        </button>
      ) : <span className="w-3.5 shrink-0" />}
      <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: statusColor(r.span.status) }} />
      <span className="truncate">{r.span.name}</span>
      <span className="ml-auto shrink-0 pl-2 text-[11px] text-muted">{r.span.span_type}</span>
      <span className={`w-16 shrink-0 text-right text-[11px] tabular-nums ${slowMs > 0 && (r.span.duration_ms ?? 0) >= slowMs ? "text-warn" : "text-muted"}`}>{fmtMs(r.span.duration_ms)}</span>
    </div>
  );
  const body = useMemo(() => (virtual ? null : rows.map((r) => renderRow(r))), [rows, selected, virtual, slowMs]); // eslint-disable-line react-hooks/exhaustive-deps
  if (rows.length === 0) return <div className="p-3 text-muted">No spans match.</div>;
  return (
    <div ref={parentRef} role="tree" aria-label="Execution tree" className="h-full overflow-auto">
      {virtual ? (
        <div style={{ height: v.getTotalSize(), position: "relative" }}>
          {v.getVirtualItems().map((vi) => renderRow(rows[vi.index], { position: "absolute", top: 0, left: 0, right: 0, transform: `translateY(${vi.start}px)` }))}
        </div>
      ) : body}
    </div>
  );
}
