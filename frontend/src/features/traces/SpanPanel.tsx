import { useQuery } from "@tanstack/react-query";
import { api } from "../../lib/api";
import { fmtDate, fmtInt, fmtMs, fmtUsd } from "../../lib/format";
import { CopyButton, ErrorState, Json, Loading, StatusPill } from "../../components/ui";

const Section = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <div className="mt-3"><h4 className="mb-1 text-[11px] font-medium uppercase tracking-wide text-muted">{title}</h4>{children}</div>
);

export default function SpanPanel({ traceId, spanId }: { traceId: string; spanId: string | null }) {
  const { data: d, error, isLoading, refetch } = useQuery({
    queryKey: ["span", traceId, spanId], queryFn: () => api.span(traceId, spanId!), enabled: !!spanId,
  });
  if (!spanId) return <div className="p-4 text-muted">Select a span to inspect it.</div>;
  if (isLoading) return <Loading label="Loading span..." />;
  if (error) return <ErrorState error={error} retry={() => refetch()} />;
  if (!d) return null;
  const a = (d.attributes ?? {}) as Record<string, unknown>;
  const model = a["llm.model"] as string | undefined;
  const tool = a["tool.name"] as string | undefined;
  const hasUsage = a["llm.usage.total_tokens"] !== undefined || a["llm.usage.prompt_tokens"] !== undefined;
  const rest = Object.fromEntries(Object.entries(a).filter(([k]) => !k.startsWith("llm.") && !k.startsWith("cost.")));
  return (
    <div className="h-full overflow-auto p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><h3 className="truncate text-sm font-semibold" title={d.name}>{d.name}</h3>
          <div className="text-[11px] text-muted">{d.span_type} · {fmtMs(d.duration_ms)} · {fmtDate(d.started_at)}</div></div>
        <div className="flex shrink-0 items-center gap-1"><StatusPill status={d.status} /><CopyButton text={JSON.stringify(d, null, 2)} label="Copy JSON" /></div>
      </div>
      <div className="mt-1 font-mono text-[11px] text-muted">span {d.id}</div>

      {d.error && (
        <Section title="Error">
          <div className="rounded-md border border-err/50 bg-err/5 p-2">
            <div className="font-medium text-err">{d.error.type}: {d.error.message}</div>
            {d.error.stacktrace && <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-muted">{d.error.stacktrace}</pre>}
          </div>
        </Section>
      )}
      {model && (
        <Section title="Model">
          <dl className="grid grid-cols-[120px_1fr] gap-y-0.5">
            <dt className="text-muted">Model</dt><dd>{model}</dd>
            {a["llm.provider"] !== undefined && <><dt className="text-muted">Provider</dt><dd>{String(a["llm.provider"])}</dd></>}
            {hasUsage && <>
              <dt className="text-muted">Prompt tokens</dt><dd>{fmtInt(a["llm.usage.prompt_tokens"] as number | undefined)}</dd>
              <dt className="text-muted">Completion</dt><dd>{fmtInt(a["llm.usage.completion_tokens"] as number | undefined)}</dd>
              <dt className="text-muted">Total tokens</dt><dd>{fmtInt(a["llm.usage.total_tokens"] as number | undefined)}</dd>
            </>}
            {a["cost.estimated_usd"] !== undefined && <><dt className="text-muted">Est. cost</dt><dd>{fmtUsd(a["cost.estimated_usd"] as number)}</dd></>}
          </dl>
        </Section>
      )}
      {tool && <Section title={`Tool: ${tool}`}><div className="text-muted">Arguments are the span input; the response is the span output.</div></Section>}
      <Section title={tool ? "Tool arguments / input" : "Input"}><Json value={d.input} /></Section>
      <Section title={tool ? "Tool response / output" : "Output"}><Json value={d.output} /></Section>
      {Object.keys(rest).length > 0 && <Section title="Attributes"><Json value={rest} /></Section>}
      {(d.events?.length ?? 0) > 0 && <Section title={`Events (${d.events.length})`}><Json value={d.events} /></Section>}
    </div>
  );
}
