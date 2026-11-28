import { ReactNode, useState } from "react";
import { AlertTriangle, Check, Copy, Loader2 } from "lucide-react";

const STATUS: Record<string, string> = {
  ok: "text-ok border-ok/40", error: "text-err border-err/40", running: "text-warn border-warn/40", cancelled: "text-muted border-line",
};
export function StatusPill({ status }: { status: string }) {
  return <span className={`inline-flex items-center rounded-full border px-2 py-px text-[11px] ${STATUS[status] ?? "text-muted border-line"}`}>{status}</span>;
}
export const statusColor = (s: string): string => (s === "error" ? "rgb(var(--err))" : s === "ok" ? "rgb(var(--ok))" : s === "running" ? "rgb(var(--warn))" : "rgb(var(--muted))");

export function Card({ title, right, children, className = "" }: { title?: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-line bg-panel ${className}`}>
      {title && <header className="flex items-center justify-between border-b border-line px-3 py-2"><h3 className="text-xs font-medium uppercase tracking-wide text-muted">{title}</h3>{right}</header>}
      <div className="p-3">{children}</div>
    </section>
  );
}
export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: string; tone?: "err" | "ok" }) {
  return (
    <div className="rounded-lg border border-line bg-panel px-3 py-2.5">
      <div className="text-[11px] uppercase tracking-wide text-muted">{label}</div>
      <div className={`mt-0.5 text-xl font-semibold tabular-nums ${tone === "err" ? "text-err" : tone === "ok" ? "text-ok" : ""}`}>{value}</div>
      {sub && <div className="text-[11px] text-muted">{sub}</div>}
    </div>
  );
}
export function Loading({ label = "Loading..." }: { label?: string }) {
  return <div role="status" className="flex items-center justify-center gap-2 py-10 text-muted"><Loader2 className="h-4 w-4 animate-spin" />{label}</div>;
}
export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-center gap-2 rounded-lg border border-err/40 bg-err/5 py-8 text-center text-err">
      <AlertTriangle className="h-5 w-5" />
      <div>Something went wrong: {(error as Error)?.message ?? "unknown error"}</div>
      {retry && <button className="btn" onClick={retry}>Retry</button>}
    </div>
  );
}
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-line py-10 text-center"><div className="font-medium">{title}</div><div className="mt-1 text-muted">{children}</div></div>;
}
export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button className="btn-ghost" title={label} onClick={async (e) => {
      e.stopPropagation();
      try { await navigator.clipboard.writeText(text); setDone(true); setTimeout(() => setDone(false), 1200); } catch { /* clipboard blocked */ }
    }}>{done ? <Check className="h-3.5 w-3.5 text-ok" /> : <Copy className="h-3.5 w-3.5" />}<span>{done ? "Copied" : label}</span></button>
  );
}
export function Json({ value, empty = "none captured" }: { value: unknown; empty?: string }) {
  if (value === null || value === undefined) return <div className="text-muted">{empty}</div>;
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return <pre className="max-h-72 overflow-auto rounded-md border border-line bg-bg p-2 font-mono text-[12px] leading-relaxed">{text}</pre>;
}
export const SNIPPET = `from tracenest import init, observe\n\ninit(project="default")\n\n@observe\ndef my_agent(question):\n    ...`;
