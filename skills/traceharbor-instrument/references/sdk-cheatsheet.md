# TraceHarbor Python SDK Cheatsheet (`0.4.0`)

Verified directly against `src/tracenest/__init__.py` and `src/tracenest/sdk/*.py` in TraceHarbor `0.4.0`.

> **Dependency note:** Importing `tracenest` loads only the Python standard library. However, running `pip install traceharbor==0.4.0` installs the full distribution's server/CLI dependencies (`fastapi`, `uvicorn`, `typer`, `pydantic`, `sqlalchemy`, `alembic`). Require `Python >= 3.11`.

## Top-Level Exports (`from tracenest import ...`)

- `init(...) -> Client`
- `observe(...)`
- `trace(name, *, attributes=None) -> Span`
- `start_span(name, span_type="custom", *, attributes=None, parent=...) -> Span`
- `get_current_span() -> Span | None`
- `flush(timeout=5.0) -> bool`
- `shutdown(timeout=5.0) -> None`
- `diagnostics() -> dict[str, Any]`
- `__version__` (`"0.4.0"`)

(`Config`, `Redactor`, `Span`, `SpanContext` are also exported from `tracenest.sdk`.)

## Verified `init()` Signature & Defaults

```python
init(
    project: str | None = None,          # env: TRACENEST_PROJECT, default "default"
    *,
    endpoint: str | None = None,         # env: TRACENEST_ENDPOINT, default "http://127.0.0.1:7331"
    data_dir: str | Path | None = None,  # default ~/.tracenest
    api_key: str | None = None,          # env: TRACENEST_API_KEY
    environment: str | None = None,
    enabled: bool | None = None,         # env: TRACENEST_ENABLED ("1"/"true"/"yes")
    sample_rate: float = 1.0,            # head sampling at trace root (0.0..1.0)
    capture_inputs: bool = True,
    capture_outputs: bool = True,
    max_payload_bytes: int = 262_144,    # 256 KB client-side cap (server default: 2 MB)
    redaction: bool | dict | Redactor = True,
    queue_size: int = 10_000,
    batch_size: int = 100,
    flush_interval: float = 1.0,
    max_retries: int = 3,
    timeout: float = 5.0,
    offline_buffer: bool = True,         # JSONL buffer under <data_dir>/sdk-buffer (50 MB max)
    tags: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
    pricing: dict[str, dict[str, float]] | None = None,  # {"model": {"input_per_1k": ..., "output_per_1k": ...}}
)
```

- Before `init()` is called, all SDK APIs are no-ops.
- If the local server is down, batches buffer to `<data_dir>/sdk-buffer` and user code is unaffected.
- Always call `flush()` before short-lived scripts exit; check `diagnostics()` for `dropped_queue_full`, `dropped_rejected`, `dropped_buffer_full`, `buffered_batches_on_disk`, and `last_error`.
- **Cost is never invented:** `cost.estimated_usd` is recorded *only* for exact model names listed in `pricing`.

## Verified `@observe`, `trace()`, `start_span()`, and `Span` Methods

```python
@observe(
    name=None,
    span_type="function",
    capture_input=None,     # False overrides global capture_inputs
    capture_output=None,    # False overrides global capture_outputs
    attributes=None,
    ignore_args=(),         # tuple of parameter names omitted from input capture
)
```

- Supports sync functions, `async def`, sync generators, and async generators.
- Exceptions are recorded and re-raised unchanged; return values are never altered.
- `trace(name, *, attributes=None)` creates a root span with `span_type="trace"` when none is active, or a nested `span_type="workflow"` span otherwise.
- `start_span(name, span_type="custom", *, attributes=None, parent=...)` attaches to the active context span by default, or an explicit `Span` / `SpanContext`.
- `Span` methods:
  - `.context` → `SpanContext(trace_id, span_id, sampled=True)`
  - `.is_recording` → `bool`
  - `.set_attribute(key, value)` / `.set_attributes(attrs)`
  - `.set_input(value)` / `.set_output(value)`
  - `.add_event(name, payload=None)`
  - `.add_link(trace_id, span_id, attributes=None)`
  - `.set_status("ok" | "error" | "cancelled", message=None)`
  - `.record_exception(exc)`
  - `.set_model(model, provider=None, **params)` → sets `llm.model`, `llm.provider`, `llm.request.<k>`
  - `.set_usage(prompt_tokens=None, completion_tokens=None, total_tokens=None)` → sets `llm.usage.*` and optional `cost.estimated_usd`
  - `.set_tool(name, **metadata)` → sets `tool.name`, `tool.<k>`
  - `.start()` / `.end()` (idempotent; also supports `with` / `async with`)

## Attribute Conventions Used by Analytics & Diagnostics

- Models / tokens / cost: `llm.model`, `llm.provider`, `llm.usage.prompt_tokens`, `llm.usage.completion_tokens`, `llm.usage.total_tokens`, `cost.estimated_usd`
- Tools: `span_type="tool"` or attribute `tool.name` (note: `tool_call_correctness` evaluator matches `span_type in ("tool", "tool_call")`)
- Agents: `span_type="agent"` (required for `/api/v1/stats/agents` and agent filter)
- Retrievers: `span_type="retriever"` (grouped separately in diagnostics time split)
- Retries: `span.add_event("retry", {"attempt": n})`

## Redaction & Privacy Notes

- SDK default sensitive keys (suffix match after `-` → `_`): `password`, `passwd`, `secret`, `token`, `api_key`, `apikey`, `authorization`, `cookie`, `set_cookie`, `private_key`, `access_key`, `credentials`. *(Note: server config also includes `auth`, while SDK `0.4.0` default list omits `auth`.)*
- Key counts like `total_tokens` are preserved.
- Redaction is best-effort. For sensitive functions use `@observe(capture_input=False)` or `ignore_args=("secret_arg",)`.

## Concurrency & Streaming Caveats

- **`asyncio` tasks** inherit context automatically via `contextvars.ContextVar`.
- **Threads / `ThreadPoolExecutor` / `asyncio.to_thread`** do **not** automatically inherit context. Pass `contextvars.copy_context().run(...)` or `start_span(..., parent=parent_span.context)`.
- **Generators / streaming:** `@observe` keeps the span open until exhaustion, does **not** capture yielded chunks as output, and re-raises `GeneratorExit` without recording an error. Wrap streaming loops manually with `start_span()` and call `span.set_output(...)` / `span.set_usage(...)` once complete.
- **Cross-process propagation:** No W3C `traceparent` header helper exists in `0.4.0`.

## Manual Instrumentation Recipes

> **No native automatic framework integrations exist in TraceHarbor `0.4.0`** for LangGraph, LangChain, CrewAI, OpenAI Agents SDK, or OTLP/OpenTelemetry. Every example below uses manual SDK wrapping only.

### 1. Plain Python Function & Workflow

```python
from tracenest import flush, init, observe, trace

init(project="my-agent", environment="dev")

@observe(name="answer_agent", span_type="agent")
def answer_agent(query: str) -> str:
    return f"Answer to: {query}"

with trace("user_request"):
    print(answer_agent("hello"))

flush()
```

### 2. Async Function

```python
import asyncio
from tracenest import flush, init, observe, trace

init(project="async-agent")

@observe(name="fetch_docs", span_type="retriever")
async def fetch_docs(query: str) -> list[str]:
    await asyncio.sleep(0.01)
    return [f"doc: {query}"]

async def main() -> None:
    with trace("async_workflow"):
        await fetch_docs("observability")

asyncio.run(main())
flush()
```

### 3. Manual LLM Call (Model, Usage, Pricing)

```python
from tracenest import init, start_span

init(
    project="my-agent",
    pricing={"my-model": {"input_per_1k": 0.001, "output_per_1k": 0.002}},
)

def call_model(prompt: str, client) -> str:
    with start_span("llm_call", span_type="llm") as span:
        span.set_model("my-model", provider="custom", temperature=0.0)
        span.set_input({"prompt": prompt})
        resp = client.complete(prompt)  # replace with your real SDK call
        span.set_output(resp.text)
        span.set_usage(
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
        )
        return resp.text
```

### 4. Tool Execution

```python
from tracenest import observe, start_span

@observe(name="lookup_customer", span_type="tool", ignore_args=("auth_header",))
def lookup_customer(customer_id: str, auth_header: str) -> dict:
    with start_span("db_read", span_type="tool") as span:
        span.set_tool("lookup_customer", source="crm")
        result = {"id": customer_id}
        span.set_output(result)
        return result
```

### 5. Thread / `ThreadPoolExecutor` Propagation

```python
import contextvars
from concurrent.futures import ThreadPoolExecutor
from tracenest import start_span

def run_parallel(items: list[str], fn) -> list:
    with start_span("fan_out", span_type="workflow"):
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(contextvars.copy_context().run, fn, item)
                for item in items
            ]
            return [f.result() for f in futures]
```

### 6. Streaming Loop (Manual Output & Usage Capture)

```python
from tracenest import start_span

def stream_answer(chunks_iter, model_name: str) -> str:
    chunks: list[str] = []
    with start_span("llm_stream", span_type="llm") as span:
        span.set_model(model_name)
        for chunk in chunks_iter:
            chunks.append(chunk)
        full = "".join(chunks)
        span.set_output(full)
        # Call span.set_usage(...) only if your provider reports final usage.
        return full
```

### 7. LangGraph Nodes (Manual Wrapping Only)

No native LangGraph adapter exists in `0.4.0`. Wrap node functions manually and pass `contextvars.copy_context()` if your runner executes sync nodes on worker threads. Internal conditional edges, checkpoints, and LLM calls are not auto-captured.

```python
from tracenest import flush, init, observe, trace

init(project="langgraph-demo")

@observe(name="planner_node", span_type="agent")
def planner(state: dict) -> dict:
    return {**state, "plan": "search"}

@observe(name="executor_node", span_type="agent")
def executor(state: dict) -> dict:
    return {**state, "done": True}

# Register planner and executor with StateGraph(...).add_node(...).
# Wrap graph.invoke(...) inside trace("graph_run") and call flush() on exit.
```

### 8. LangChain Workflow (Manual Wrapping Only)

No native `BaseCallbackHandler` exists in `0.4.0`. Wrap the outer chain invocation and any custom tool functions manually. Internal prompt rendering, retries, and model token metadata are not auto-captured unless you extract them from the returned response and call `span.set_model()` / `span.set_usage()`.

```python
from tracenest import start_span, trace

def run_chain(chain, payload: dict):
    with trace("langchain_run"):
        with start_span("chain_invoke", span_type="chain") as span:
            span.set_input(payload)
            result = chain.invoke(payload)
            span.set_output(result)
            return result
```

### 9. CrewAI Execution (Manual Wrapping Only)

No native CrewAI event listener exists in `0.4.0`. Wrap `crew.kickoff()` and any custom tool functions you own. Internal agent delegations, task chains, and LLM calls are not auto-captured.

```python
from tracenest import start_span, trace

def run_crew(crew, inputs: dict):
    with trace("crewai_run"):
        with start_span("crew_kickoff", span_type="agent") as span:
            span.set_input(inputs)
            result = crew.kickoff(inputs=inputs)
            span.set_output(str(result))
            return result
```

### 10. OpenAI Agents SDK (Manual Wrapping Only)

No native `TracingProcessor` exists in `0.4.0` (and no optional extra is declared for it). You can wrap `Runner.run(...)` and your own tool functions manually with `trace()` / `start_span()`. Internal handoffs, guardrails, and per-generation token usage are not auto-captured unless extracted manually from the run result.

```python
from tracenest import start_span, trace

async def run_openai_agent(runner_cls, agent, user_input: str):
    with trace("openai_agents_run"):
        with start_span("runner_run", span_type="agent") as span:
            span.set_input({"input": user_input})
            result = await runner_cls.run(agent, user_input)
            span.set_output(getattr(result, "final_output", None))
            return result
```
