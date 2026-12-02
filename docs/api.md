# REST API v1

Interactive docs: `/docs`; schema: `/api/v1/openapi.json`. Errors: `{"error": {"code", "message", "request_id", "details"}}`.
Every response carries `X-Request-ID`.

Implemented: `GET /health`, `GET /api/v1/{health,version}`; projects (`GET/POST /projects`, `GET/PATCH /projects/{id|slug}`, API keys under `/projects/{id}/api-keys`);
`POST /ingest/events`; `GET/POST /traces`, `GET /traces/compare?a=&b=`, `GET/DELETE /traces/{id}`, `/traces/{id}/{spans,spans/{span_id},graph,timeline,diagnostics,export?format=json|markdown|pytest}`; `POST /import`; `GET/PATCH /settings`; `GET /stream` (SSE);
analytics under `/stats/`: `overview`, `timeseries?bucket=hour|day`, `tools`, `tools/detail?name=`, `models`, `agents`, `facets` (all accept `project, environment, started_after, started_before`; overview also `status`).
Statistics are computed from stored data only: tokens/cost are `null` (not 0) when nothing reported them; cost covers only spans from models priced via `init(pricing=...)`; tool input schemas are *inferred* from recorded calls.
List filters: `project,status,q,agent,model,tool,tag,has_error,min/max_duration_ms,started_after/before,sort,order,limit(<=500),offset`.

Not implemented yet (later phases): replays, evaluations, datasets, experiments endpoints.

## Ingestion contract (schema_version "1")
```json
{"schema_version":"1","project":"my-agent","environment":"dev","events":[
 {"event_id":"<8-64 chars, stable>","type":"span.start|span.end|span.event|trace.start|trace.end",
  "trace_id":"...","span_id":"...","timestamp":"ISO-8601","data":{...}}]}
```
Duplicates (same `event_id`) are ignored; invalid events are returned in `rejected` without failing the batch; unknown fields are preserved.
Limits: `max_request_bytes` (10 MB), `max_payload_bytes` per payload (2 MB, stored as a truncation marker beyond that).
