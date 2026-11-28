import { useMemo } from "react";
import type { Timeline, TimelineItem } from "../../types";
import { fmtMs } from "../../lib/format";
import { statusColor } from "../../components/ui";

export default function TimelineView({ timeline, selected, onSelect, search }: {
  timeline: Timeline; selected: string | null; onSelect: (id: string) => void; search: string;
}) {
  const { rows, total } = useMemo(() => {
    const parent = new Map(timeline.items.map((i) => [i.id, i.parent_span_id]));
    const depth = (i: TimelineItem) => { let d = 0; for (let p = i.parent_span_id; p && parent.has(p) && d < 50; p = parent.get(p) ?? null) d++; return d; };
    const total = Math.max(1, ...timeline.items.map((i) => i.offset_ms + (i.duration_ms ?? 0)));
    return { rows: timeline.items.map((i) => ({ i, d: depth(i) })), total };
  }, [timeline]);
  const needle = search.trim().toLowerCase();
  return (
    <div className="h-full overflow-auto p-2" role="list" aria-label="Timeline">
      <div className="mb-1 flex justify-between pl-[220px] text-[11px] text-muted"><span>0</span><span>{fmtMs(total / 2)}</span><span>{fmtMs(total)}</span></div>
      {rows.map(({ i, d }) => {
        const dim = needle && !i.name.toLowerCase().includes(needle);
        return (
          <div key={i.id} role="listitem" onClick={() => onSelect(i.id)}
            className={`flex h-7 cursor-pointer items-center rounded ${selected === i.id ? "bg-accent/20" : "hover:bg-raised"} ${dim ? "opacity-30" : ""}`}>
            <div className="w-[220px] shrink-0 truncate pr-2" style={{ paddingLeft: d * 10 }} title={i.name}>{i.name}</div>
            <div className="relative h-4 flex-1">
              <div className="absolute top-0 h-4 min-w-[2px] rounded-sm" title={`${fmtMs(i.duration_ms)} @ +${fmtMs(i.offset_ms)}`}
                style={{ left: `${(i.offset_ms / total) * 100}%`, width: `${((i.duration_ms ?? 0) / total) * 100}%`, background: statusColor(i.status), opacity: 0.85 }} />
            </div>
            <div className="w-16 shrink-0 text-right text-[11px] tabular-nums text-muted">{fmtMs(i.duration_ms)}</div>
          </div>
        );
      })}
    </div>
  );
}
