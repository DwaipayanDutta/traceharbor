import { createContext, ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { qs } from "../lib/api";
import { Range, rangeStart } from "../lib/format";

interface Scope { project: string; environment: string; range: Range; status: string }
interface Ctx extends Scope { set: (p: Partial<Scope>) => void; query: () => string; startedAfter: () => string | undefined }

const ScopeCtx = createContext<Ctx | null>(null);
export function ScopeProvider({ children }: { children: ReactNode }) {
  const [s, setS] = useState<Scope>({ project: "", environment: "", range: "all", status: "" });
  const value = useMemo<Ctx>(() => ({
    ...s,
    set: (p) => setS((o) => ({ ...o, ...p })),
    startedAfter: () => rangeStart(s.range),
    query: () => qs({ project: s.project, environment: s.environment, status: s.status, started_after: rangeStart(s.range) }),
  }), [s]);
  return <ScopeCtx.Provider value={value}>{children}</ScopeCtx.Provider>;
}
export function useScope(): Ctx {
  const c = useContext(ScopeCtx);
  if (!c) throw new Error("ScopeProvider missing");
  return c;
}

/** Server-sent events: refresh data whenever new spans are ingested. */
export function useLive(): boolean {
  const qc = useQueryClient();
  const [live, setLive] = useState(false);
  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const es = new EventSource("/api/v1/stream");
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    es.addEventListener("traces.updated", () => qc.invalidateQueries());
    return () => es.close();
  }, [qc]);
  return live;
}

export type Theme = "dark" | "light";
export function useTheme(): [Theme, (t: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try { return (localStorage.getItem("tracenest-theme") as Theme) || "dark"; } catch { return "dark"; }
  });
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("tracenest-theme", theme); } catch { /* storage unavailable */ }
  }, [theme]);
  return [theme, setTheme];
}

/** `/` focuses search, `g` then o/t/g/l/a/s navigates. Ignored while typing. */
export function useHotkeys() {
  const nav = useNavigate();
  useEffect(() => {
    let pendingG = 0;
    const routes: Record<string, string> = { o: "/", t: "/traces", c: "/compare", g: "/graph", l: "/tools", a: "/analytics", r: "/replay", e: "/eval", s: "/settings" };
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el && (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") {
        const input = document.querySelector<HTMLInputElement>("[data-search]");
        if (input) { e.preventDefault(); input.focus(); }
      } else if (e.key === "g") { pendingG = Date.now(); }
      else if (pendingG && Date.now() - pendingG < 1200 && routes[e.key]) { nav(routes[e.key]); pendingG = 0; }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [nav]);
}
