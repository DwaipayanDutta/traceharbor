import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Code2, Database, GitFork, MessageSquare } from "lucide-react";
import { api } from "../../lib/api";
import { fmtDate, fmtInt, fmtMs, fmtUsd } from "../../lib/format";
import { CopyButton, ErrorState, Json, Loading, StatusPill } from "../../components/ui";
import ConversationView, { extractMessages } from "../../components/ConversationView";
import AddToDatasetModal from "../../components/AddToDatasetModal";

const Section = ({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) => (
  <div className="mt-3">
    <div className="mb-1 flex items-center justify-between gap-2">
      <h4 className="text-[11px] font-medium uppercase tracking-wide text-muted">{title}</h4>
      {right}
    </div>
    {children}
  </div>
);

function PayloadBlock({ title, value, empty }: { title: string; value: unknown; empty?: string }) {
  const messages = extractMessages(value);
  const [raw, setRaw] = useState(false);
  const hasChat = messages.length > 0;
  return (
    <Section
      title={title}
      right={hasChat ? (
        <div className="inline-flex rounded border border-line bg-bg p-0.5 text-[11px]">
          <button
            type="button"
            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 ${!raw ? "bg-raised text-fg" : "text-muted hover:text-fg"}`}
            onClick={() => setRaw(false)}
          >
            <MessageSquare className="h-3 w-3" />Conversation
          </button>
          <button
            type="button"
            className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 ${raw ? "bg-raised text-fg" : "text-muted hover:text-fg"}`}
            onClick={() => setRaw(true)}
          >
            <Code2 className="h-3 w-3" />Raw JSON
          </button>
        </div>
      ) : undefined}
    >
      {hasChat && !raw ? <ConversationView messages={messages} /> : <Json value={value} empty={empty} />}
    </Section>
  );
}

export default function SpanPanel({ traceId, spanId }: { traceId: string; spanId: string | null }) {
  const nav = useNavigate();
  const [datasetOpen, setDatasetOpen] = useState(false);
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
  const defaultOverrideType = tool || d.span_type === "tool" ? "tool_response" : model || d.span_type === "llm" ? "model_response" : "output";

  return (
    <div className="h-full overflow-auto p-3">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0"><h3 className="truncate text-sm font-semibold" title={d.name}>{d.name}</h3>
          <div className="text-[11px] text-muted">{d.span_type} · {fmtMs(d.duration_ms)} · {fmtDate(d.started_at)}</div></div>
        <div className="flex shrink-0 items-center gap-1"><StatusPill status={d.status} /><CopyButton text={JSON.stringify(d, null, 2)} label="Copy JSON" /></div>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2">
        <span className="font-mono text-[11px] text-muted">span {d.id}</span>
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            className="btn-ghost text-[11px]"
            onClick={() => nav(`/replay?traceId=${encodeURIComponent(traceId)}&spanId=${encodeURIComponent(d.id)}&mode=branch&overrideType=${defaultOverrideType}`, {
              state: { prefillValue: d.output ?? d.input ?? {} },
            })}
          >
            <GitFork className="h-3 w-3" />Fork / Override
          </button>
          <button
            type="button"
            className="btn-ghost text-[11px]"
            onClick={() => setDatasetOpen(true)}
          >
            <Database className="h-3 w-3" />+ Dataset
          </button>
        </div>
      </div>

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
      <PayloadBlock title={tool ? "Tool arguments / input" : "Input"} value={d.input} />
      <PayloadBlock title={tool ? "Tool response / output" : "Output"} value={d.output} />
      {Object.keys(rest).length > 0 && <Section title="Attributes"><Json value={rest} /></Section>}
      {(d.events?.length ?? 0) > 0 && <Section title={`Events (${d.events.length})`}><Json value={d.events} /></Section>}

      <AddToDatasetModal
        open={datasetOpen}
        onClose={() => setDatasetOpen(false)}
        initialInput={d.input}
        initialExpectedOutput={d.output}
        sourceTraceId={traceId}
        sourceSpanId={d.id}
      />
    </div>
  );
}
