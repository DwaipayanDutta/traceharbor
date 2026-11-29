import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { useTheme } from "../../hooks/useApp";
import { Card, CopyButton, ErrorState, Loading } from "../../components/ui";

function Privacy() {
  const qc = useQueryClient();
  const { data: s, error, isLoading } = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const [form, setForm] = useState({ enabled: true, detect: true, keys: "", patterns: "", retention: "" });
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    if (s) setForm({ enabled: s.redaction.enabled, detect: s.redaction.detect_secrets, keys: s.redaction.keys.join(", "), patterns: s.redaction.patterns.join("\n"), retention: s.retention_days?.toString() ?? "" });
  }, [s]);
  const save = useMutation({
    mutationFn: () => api.patchSettings({
      redaction: { enabled: form.enabled, detect_secrets: form.detect, keys: form.keys.split(",").map((k) => k.trim()).filter(Boolean), patterns: form.patterns.split("\n").map((k) => k.trim()).filter(Boolean) },
      retention_days: form.retention ? Number(form.retention) : null,
    }),
    onSuccess: () => { setSaved(true); qc.invalidateQueries({ queryKey: ["settings"] }); setTimeout(() => setSaved(false), 1500); },
  });
  if (isLoading) return <Loading />;
  if (error) return <ErrorState error={error} />;
  return (
    <Card title="Privacy, redaction and retention">
      <div className="space-y-3">
        <label className="flex items-center gap-2"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />Redact sensitive data on ingest and export</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={form.detect} onChange={(e) => setForm({ ...form, detect: e.target.checked })} />Detect secret-looking values (API keys, JWTs, private keys)</label>
        <label className="block"><div className="mb-1 text-muted">Sensitive key names (comma separated; matched by suffix)</div><input aria-label="Sensitive keys" className="field w-full" value={form.keys} onChange={(e) => setForm({ ...form, keys: e.target.value })} /></label>
        <label className="block"><div className="mb-1 text-muted">Extra regex patterns (one per line)</div><textarea aria-label="Redaction patterns" rows={3} className="field w-full font-mono" value={form.patterns} onChange={(e) => setForm({ ...form, patterns: e.target.value })} /></label>
        <label className="block"><div className="mb-1 text-muted">Retention: delete traces older than N days (blank = keep forever; applied at server start)</div><input aria-label="Retention days" type="number" min={1} className="field w-32" value={form.retention} onChange={(e) => setForm({ ...form, retention: e.target.value })} /></label>
        <div className="flex items-center gap-2"><button className="btn" onClick={() => save.mutate()} disabled={save.isPending}>Save</button>
          {saved && <span className="text-ok">Saved</span>}{save.error && <span className="text-err">{(save.error as Error).message}</span>}</div>
        <div className="text-[11px] text-muted">Redaction applies to newly ingested data. Already stored payloads are not rewritten. Redaction is best-effort; use <code>capture_inputs=False</code> in the SDK for sensitive code paths.</div>
      </div>
    </Card>
  );
}

function Keys() {
  const qc = useQueryClient();
  const projects = useQuery({ queryKey: ["projects"], queryFn: api.projects });
  const [pid, setPid] = useState("");
  const [newKey, setNewKey] = useState<string | null>(null);
  useEffect(() => { if (!pid && projects.data?.items.length) setPid(projects.data.items[0].id); }, [projects.data, pid]);
  const keys = useQuery({ queryKey: ["keys", pid], queryFn: () => api.apiKeys(pid), enabled: !!pid });
  const create = useMutation({ mutationFn: () => api.createKey(pid, ["ingest", "read"]), onSuccess: (r) => { setNewKey(r.key); qc.invalidateQueries({ queryKey: ["keys", pid] }); } });
  const revoke = useMutation({ mutationFn: (kid: string) => api.revokeKey(pid, kid), onSuccess: () => qc.invalidateQueries({ queryKey: ["keys", pid] }) });
  return (
    <Card title="API keys (only needed when the server is exposed beyond localhost)">
      <div className="mb-2 flex items-center gap-2">
        <select aria-label="Key project" className="field" value={pid} onChange={(e) => { setPid(e.target.value); setNewKey(null); }}>{projects.data?.items.map((p) => <option key={p.id} value={p.id}>{p.slug}</option>)}</select>
        <button className="btn" disabled={!pid || create.isPending} onClick={() => create.mutate()}>Create key</button>
      </div>
      {newKey && <div className="mb-2 rounded-md border border-warn/50 bg-warn/5 p-2"><div className="text-warn">Copy this key now. It cannot be shown again.</div><div className="mt-1 flex items-center gap-2"><code className="break-all font-mono text-[12px]">{newKey}</code><CopyButton text={newKey} /></div></div>}
      {keys.error && <ErrorState error={keys.error} />}
      {keys.data && keys.data.items.length === 0 && <div className="text-muted">No keys for this project.</div>}
      {keys.data && keys.data.items.length > 0 && (
        <table className="w-full"><tbody>{keys.data.items.map((k) => (
          <tr key={k.id} className="border-t border-line"><td className="td font-mono text-[12px]">{k.id.slice(0, 8)}</td><td className="td text-muted">{k.scopes.join(", ")}</td>
            <td className="td text-muted">{new Date(k.created_at).toLocaleDateString()}</td>
            <td className="td text-right">{k.revoked_at ? <span className="text-muted">revoked</span> : <button className="btn-ghost hover:!text-err" onClick={() => window.confirm("Revoke this key?") && revoke.mutate(k.id)}>Revoke</button>}</td></tr>))}</tbody></table>)}
    </Card>
  );
}

export default function Settings() {
  const [theme, setTheme] = useTheme();
  const settings = useQuery({ queryKey: ["settings"], queryFn: api.settings });
  const health = useQuery({ queryKey: ["health"], queryFn: api.health });
  const endpoint = window.location.origin;
  const snippet = `pip install traceharbor\n\nfrom tracenest import init, observe\n\ninit(project="default", endpoint="${endpoint}")\n\n@observe(name="my_agent", span_type="agent")\ndef my_agent(question):\n    ...`;
  const s = settings.data;
  return (
    <div className="space-y-3">
      <h1 className="text-base font-semibold">Settings</h1>
      <div className="grid gap-3 lg:grid-cols-2">
        <div className="space-y-3">
          <Card title="Storage and server">
            {settings.isLoading && <Loading />}{settings.error && <ErrorState error={settings.error} />}
            {s && <dl className="grid grid-cols-[150px_1fr] gap-y-1">
              <dt className="text-muted">Data directory</dt><dd className="break-all font-mono text-[12px]">{s.data_dir}</dd>
              <dt className="text-muted">Database</dt><dd>{s.database === "sqlite" ? "SQLite (local file)" : "External database"}</dd>
              <dt className="text-muted">Listening on</dt><dd>{s.host}:{s.port}</dd>
              <dt className="text-muted">Authentication</dt><dd>{s.auth_required ? "API key required" : "Not required (localhost)"}</dd>
              <dt className="text-muted">External telemetry</dt><dd className="text-ok">{s.external_telemetry ? "enabled" : "none - data never leaves this machine"}</dd>
              <dt className="text-muted">Max payload</dt><dd>{(s.max_payload_bytes / 1024).toLocaleString()} KB</dd>
              <dt className="text-muted">Max request</dt><dd>{(s.max_request_bytes / 1048576).toFixed(0)} MB</dd></dl>}
            <div className="mt-2 text-[11px] text-muted">Host, port and data directory are changed with CLI flags or <code>tracenest config set</code> and apply on restart.</div>
          </Card>
          <Privacy />
          <Card title="Appearance">
            <select aria-label="Theme" className="field" value={theme} onChange={(e) => setTheme(e.target.value as "dark" | "light")}><option value="dark">Dark</option><option value="light">Light</option></select>
          </Card>
        </div>
        <div className="space-y-3">
          <Card title="SDK setup" right={<CopyButton text={snippet} />}><pre className="overflow-auto rounded-md border border-line bg-bg p-2 font-mono text-[12px]">{snippet}</pre></Card>
          <Card title="Server diagnostics">
            {health.error && <ErrorState error={health.error} />}
            {health.data && <dl className="grid grid-cols-[150px_1fr] gap-y-1">
              <dt className="text-muted">Status</dt><dd className="text-ok">{health.data.status}</dd><dt className="text-muted">Version</dt><dd>{health.data.version}</dd>
              <dt className="text-muted">Process ID</dt><dd>{health.data.pid}</dd><dt className="text-muted">Schema revision</dt><dd>{health.data.schema_revision}</dd></dl>}
            <div className="mt-2 text-[11px] text-muted">More checks: run <code>tracenest doctor</code>.</div>
          </Card>
          <Keys />
        </div>
      </div>
    </div>
  );
}
