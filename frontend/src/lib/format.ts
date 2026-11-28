export const fmtMs = (v: number | null | undefined): string =>
  v == null ? "-" : v >= 60000 ? `${(v / 60000).toFixed(1)} min` : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v.toFixed(v < 10 ? 2 : 0)} ms`;
export const fmtInt = (v: number | null | undefined): string => (v == null ? "-" : v.toLocaleString());
export const fmtPct = (v: number | null | undefined): string => (v == null ? "-" : `${(v * 100).toFixed(1)}%`);
export const fmtUsd = (v: number | null | undefined): string => (v == null ? "-" : `$${v < 1 ? v.toFixed(4) : v.toFixed(2)}`);
export const fmtDate = (iso: string | null | undefined): string => (iso ? new Date(iso).toLocaleString() : "-");
export const shortId = (id: string): string => (id.length > 12 ? `${id.slice(0, 8)}…${id.slice(-4)}` : id);

export type Range = "1h" | "24h" | "7d" | "30d" | "all";
const MS: Record<Exclude<Range, "all">, number> = { "1h": 3.6e6, "24h": 8.64e7, "7d": 6.048e8, "30d": 2.592e9 };
/** Start of range, floored to the minute so query keys stay stable between renders. */
export function rangeStart(range: Range, now = Date.now()): string | undefined {
  if (range === "all") return undefined;
  const t = Math.floor((now - MS[range]) / 60000) * 60000;
  return new Date(t).toISOString();
}
