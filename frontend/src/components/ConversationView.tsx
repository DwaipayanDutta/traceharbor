import { useState } from "react";
import { ChevronDown, ChevronRight, Wrench } from "lucide-react";

export interface NormalizedToolCall {
  id?: string;
  name: string;
  arguments: unknown;
}

export interface NormalizedMessage {
  role: string;
  name?: string;
  content: string;
  toolCalls?: NormalizedToolCall[];
  toolCallId?: string;
}

const KNOWN_ROLES = new Set(["system", "developer", "user", "assistant", "tool", "function", "model"]);

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function formatContent(content: unknown): string {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    const parts = content.map((part) => {
      if (typeof part === "string") return part;
      if (isRecord(part)) {
        if (part.type === "text" && typeof part.text === "string") return part.text;
        if (part.type === "tool_use") return `[tool_use: ${String(part.name ?? "tool")}]`;
        if (part.type === "tool_result") return formatContent(part.content);
        if (part.type === "image_url") return "[image]";
      }
      return JSON.stringify(part, null, 2);
    });
    return parts.filter(Boolean).join("\n\n");
  }
  return JSON.stringify(content, null, 2);
}

function extractToolCalls(msg: Record<string, unknown>): NormalizedToolCall[] | undefined {
  const out: NormalizedToolCall[] = [];
  if (Array.isArray(msg.tool_calls)) {
    for (const tc of msg.tool_calls) {
      if (!isRecord(tc)) continue;
      const fn = isRecord(tc.function) ? tc.function : tc;
      const name = String(fn.name ?? tc.name ?? "tool");
      let args: unknown = fn.arguments ?? tc.input ?? {};
      if (typeof args === "string") {
        try { args = JSON.parse(args); } catch { /* keep raw string */ }
      }
      out.push({ id: typeof tc.id === "string" ? tc.id : undefined, name, arguments: args });
    }
  }
  if (Array.isArray(msg.content)) {
    for (const block of msg.content) {
      if (isRecord(block) && block.type === "tool_use") {
        out.push({
          id: typeof block.id === "string" ? block.id : undefined,
          name: String(block.name ?? "tool"),
          arguments: block.input ?? {},
        });
      }
    }
  }
  if (isRecord(msg.function_call)) {
    let args: unknown = msg.function_call.arguments ?? {};
    if (typeof args === "string") {
      try { args = JSON.parse(args); } catch { /* keep raw string */ }
    }
    out.push({ name: String(msg.function_call.name ?? "function"), arguments: args });
  }
  return out.length > 0 ? out : undefined;
}

function normalizeSingleMessage(raw: unknown): NormalizedMessage | null {
  if (!isRecord(raw)) return null;
  if (typeof raw.role !== "string" && !Array.isArray(raw.tool_calls) && raw.type !== "message") return null;
  const role = String(raw.role ?? "assistant").toLowerCase();
  if (!KNOWN_ROLES.has(role) && !("content" in raw) && !("tool_calls" in raw)) return null;
  const toolCalls = extractToolCalls(raw);
  const textContent = Array.isArray(raw.content)
    ? raw.content
        .filter((b) => !(isRecord(b) && b.type === "tool_use"))
        .map((b) => (isRecord(b) && b.type === "text" ? String(b.text ?? "") : formatContent(b)))
        .filter(Boolean)
        .join("\n\n")
    : formatContent(raw.content);

  return {
    role,
    name: typeof raw.name === "string" ? raw.name : undefined,
    content: textContent,
    toolCalls,
    toolCallId: typeof raw.tool_call_id === "string" ? raw.tool_call_id : undefined,
  };
}

/** Extract normalized conversation messages from common LLM input/output payload shapes. */
export function extractMessages(value: unknown): NormalizedMessage[] {
  if (value == null) return [];
  if (Array.isArray(value)) {
    const msgs = value.map(normalizeSingleMessage).filter((m): m is NormalizedMessage => m !== null);
    return msgs.length > 0 && msgs.length === value.length ? msgs : [];
  }
  if (!isRecord(value)) return [];

  // OpenAI / LiteLLM / LangChain input: { messages: [...] }
  if (Array.isArray(value.messages)) {
    const sys = typeof value.system === "string" ? [{ role: "system", content: value.system }] : [];
    const rest = value.messages.map(normalizeSingleMessage).filter((m): m is NormalizedMessage => m !== null);
    if (rest.length > 0) return [...sys, ...rest];
  }

  // OpenAI response: { choices: [{ message: { role, content, tool_calls } }] }
  if (Array.isArray(value.choices)) {
    const msgs: NormalizedMessage[] = [];
    for (const ch of value.choices) {
      if (!isRecord(ch)) continue;
      if (ch.message) {
        const m = normalizeSingleMessage(ch.message);
        if (m) msgs.push(m);
      } else if (typeof ch.text === "string") {
        msgs.push({ role: "assistant", content: ch.text });
      }
    }
    if (msgs.length > 0) return msgs;
  }

  // Anthropic response or single message dict
  const single = normalizeSingleMessage(value);
  if (single) return [single];

  // Nested input/message wrapper
  if (isRecord(value.message)) {
    const nested = normalizeSingleMessage(value.message);
    if (nested) return [nested];
  }
  return [];
}

const ROLE_STYLES: Record<string, string> = {
  system: "border-warn/40 bg-warn/5 text-warn",
  developer: "border-warn/40 bg-warn/5 text-warn",
  user: "border-accent/40 bg-accent/10 text-accent",
  assistant: "border-ok/40 bg-ok/10 text-ok",
  model: "border-ok/40 bg-ok/10 text-ok",
  tool: "border-line bg-raised text-fg",
  function: "border-line bg-raised text-fg",
};

function MessageCard({ msg }: { msg: NormalizedMessage }) {
  const isLongSystem = (msg.role === "system" || msg.role === "developer") && msg.content.length > 240;
  const [collapsed, setCollapsed] = useState(isLongSystem);
  const badgeStyle = ROLE_STYLES[msg.role] ?? "border-line bg-raised text-muted";

  return (
    <div className="rounded-md border border-line bg-bg p-2.5 text-[12px]">
      <div className="mb-1.5 flex items-center gap-2">
        <span className={`inline-flex items-center rounded border px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide ${badgeStyle}`}>
          {msg.role}
        </span>
        {msg.name && <span className="font-mono text-[11px] text-muted">{msg.name}</span>}
        {msg.toolCallId && <span className="font-mono text-[10px] text-muted">#{msg.toolCallId}</span>}
        {isLongSystem && (
          <button
            type="button"
            className="btn-ghost ml-auto text-[11px]"
            onClick={() => setCollapsed((c) => !c)}
          >
            {collapsed ? <ChevronRight className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
            {collapsed ? `Expand (${msg.content.length} chars)` : "Collapse"}
          </button>
        )}
      </div>

      {msg.content && (
        <div className={`whitespace-pre-wrap break-words leading-relaxed ${collapsed ? "line-clamp-2 text-muted" : ""}`}>
          {msg.content}
        </div>
      )}

      {msg.toolCalls && msg.toolCalls.length > 0 && (
        <div className="mt-2 space-y-1.5">
          {msg.toolCalls.map((tc, idx) => (
            <div key={tc.id ?? idx} className="rounded border border-line bg-panel p-2">
              <div className="flex items-center gap-1.5 text-[11px] font-medium text-accent">
                <Wrench className="h-3 w-3" />
                <span className="font-mono">{tc.name}</span>
                {tc.id && <span className="ml-auto font-mono text-[10px] text-muted">{tc.id}</span>}
              </div>
              <pre className="mt-1 overflow-auto font-mono text-[11px] text-muted">
                {typeof tc.arguments === "string" ? tc.arguments : JSON.stringify(tc.arguments, null, 2)}
              </pre>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function ConversationView({ messages }: { messages: NormalizedMessage[] }) {
  return (
    <div className="max-h-96 space-y-2 overflow-auto pr-0.5" data-testid="conversation-view">
      {messages.map((m, i) => (
        <MessageCard key={i} msg={m} />
      ))}
    </div>
  );
}
