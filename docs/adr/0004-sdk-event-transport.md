# ADR 0004: SDK event transport
Status: accepted. Fire-and-forget events (span/trace start/end/event) over HTTP JSON batches from a daemon thread; bounded queue; retry with backoff and a circuit breaker; offline JSONL buffer; stable `event_id` for idempotency. Events (not finished spans) so long-running traces are visible live and crashes still leave partial data.
