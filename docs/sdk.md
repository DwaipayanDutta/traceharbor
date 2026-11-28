# Python SDK

Standard library only. Import cost is small; nothing is sent until `init()` is called. Before `init()`, all APIs are no-ops.

## API
- `init(project, endpoint=..., data_dir=..., api_key=None, environment=None, sample_rate=1.0, capture_inputs=True, capture_outputs=True, redaction=True|dict, queue_size=10000, batch_size=100, flush_interval=1.0, max_retries=3, offline_buffer=True, tags, metadata, pricing)`
- `@observe` / `@observe(name=, span_type=, capture_input=, capture_output=, attributes=, ignore_args=)` - sync, async, generators, async generators.
- `trace(name)` - root workflow context manager (nested -> `workflow` span). `start_span(name, span_type, parent=)`.
- Span methods: `set_attribute(s)`, `set_input/output`, `add_event`, `add_link`, `set_status`, `record_exception`, `set_model`, `set_usage`, `set_tool`.
- `flush(timeout)`, `shutdown()`, `diagnostics()`. `get_current_span()`.

Env defaults: `TRACENEST_ENDPOINT`, `TRACENEST_API_KEY`, `TRACENEST_PROJECT`, `TRACENEST_ENABLED`.

## Guarantees
- Exceptions are recorded and re-raised unchanged; return values untouched; SDK internal errors are swallowed.
- `enqueue` never blocks; full queue => event dropped and counted (`dropped_queue_full`).
- Server down => batches persisted to `<data_dir>/sdk-buffer` (bounded, 50 MB) and re-sent later; `shutdown()` persists leftovers.
- Sampling is decided once per trace root; children inherit.

## Context propagation
`asyncio` tasks inherit context. Threads/`ThreadPoolExecutor` do **not**: use `contextvars.copy_context().run(fn)` or `start_span(..., parent=span.context)`.

## Attribute conventions
`llm.model`, `llm.provider`, `llm.request.*`, `llm.usage.{prompt,completion,total}_tokens`, `tool.name`, `cost.estimated_usd` (only for models listed in `pricing`).
Agent filtering uses span_type `agent`.

## Collection vs. replay
This SDK **collects**. It never re-runs your code. Replay (Phase 5) will be a separate, permissioned feature.
