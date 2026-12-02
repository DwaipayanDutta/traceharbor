import { NavLink, Outlet } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Activity, BarChart3, FlaskConical, GitBranch, GitCompareArrows, GitFork, LayoutDashboard, List, Moon, Settings as Cog, Sun, Wrench } from "lucide-react";
import { api } from "../lib/api";
import { useHotkeys, useLive, useScope, useTheme } from "../hooks/useApp";
import type { Range } from "../lib/format";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/traces", label: "Traces", icon: List },
  { to: "/graph", label: "Execution Graph", icon: GitBranch },
  { to: "/tools", label: "Tools", icon: Wrench },
  { to: "/analytics", label: "Analytics", icon: BarChart3 },
  { to: "/replay", label: "Replay Lab", icon: GitFork },
  { to: "/eval", label: "Eval Studio", icon: FlaskConical },
  { to: "/compare", label: "Compare", icon: GitCompareArrows },
  { to: "/settings", label: "Settings", icon: Cog },
];

export function ScopeBar() {
  const s = useScope();
  const facets = useQuery({ queryKey: ["facets", s.project], queryFn: () => api.facets(s.project || undefined) });
  return (
    <div className="flex flex-wrap items-center gap-2">
      <select aria-label="Project" className="field" value={s.project} onChange={(e) => s.set({ project: e.target.value })}>
        <option value="">All projects</option>{facets.data?.projects.map((p) => <option key={p}>{p}</option>)}
      </select>
      <select aria-label="Environment" className="field" value={s.environment} onChange={(e) => s.set({ environment: e.target.value })}>
        <option value="">All environments</option>{facets.data?.environments.map((p) => <option key={p}>{p}</option>)}
      </select>
      <select aria-label="Date range" className="field" value={s.range} onChange={(e) => s.set({ range: e.target.value as Range })}>
        <option value="1h">Last hour</option><option value="24h">Last 24 hours</option><option value="7d">Last 7 days</option>
        <option value="30d">Last 30 days</option><option value="all">All time</option>
      </select>
    </div>
  );
}

export default function Layout() {
  const live = useLive();
  useHotkeys();
  const [theme, setTheme] = useTheme();
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 15000 });
  return (
    <div className="flex h-full">
      <aside className="flex w-52 shrink-0 flex-col border-r border-line bg-panel">
        <div className="px-4 py-3"><div className="text-sm font-semibold">TraceHarbor</div><div className="text-[11px] text-muted">Observe. Debug. Replay. Evaluate.</div></div>
        <nav className="flex-1 space-y-0.5 px-2">
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className={({ isActive }) => `flex items-center gap-2 rounded-md px-2.5 py-1.5 ${isActive ? "bg-accent/15 text-accent" : "text-muted hover:bg-raised hover:text-fg"}`}>
              <Icon className="h-4 w-4" />{label}
            </NavLink>
          ))}
        </nav>
        <div className="space-y-1 border-t border-line px-3 py-2 text-[11px] text-muted">
          <div className="flex items-center gap-1.5"><Activity className={`h-3 w-3 ${live ? "text-ok" : ""}`} />{live ? "Live" : "Not streaming"}</div>
          <div>{health.data ? `v${health.data.version}` : health.error ? "Server unreachable" : "..."}</div>
          <div>Local only. No telemetry.</div>
          <button className="btn-ghost -ml-1.5" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label="Toggle theme">
            {theme === "dark" ? <Sun className="h-3.5 w-3.5" /> : <Moon className="h-3.5 w-3.5" />}{theme === "dark" ? "Light theme" : "Dark theme"}
          </button>
          <div>Keys: <kbd>/</kbd> search, <kbd>g</kbd> then <kbd>o t c g l a r e s</kbd></div>
        </div>
      </aside>
      <main className="min-w-0 flex-1 overflow-auto p-4"><Outlet /></main>
    </div>
  );
}
