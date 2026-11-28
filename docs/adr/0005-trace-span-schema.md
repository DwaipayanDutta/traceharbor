# ADR 0005: Trace/span schema v1
Status: accepted. See `schemas/events.py`. Versioned (`schema_version`), unknown fields preserved, OTel-style hex ids, attribute naming conventions (`llm.*`, `tool.*`). Parent ids carry no FK so out-of-order delivery works.
