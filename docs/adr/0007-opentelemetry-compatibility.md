# ADR 0007: OpenTelemetry compatibility (planned)
Status: accepted for Phase 7. IDs already follow OTel sizes (16-byte trace, 8-byte span). OTLP/HTTP ingestion will be normalised into the v1 event model, preserving unknown attributes; W3C trace context for propagation; no experimental attribute is mandatory.
