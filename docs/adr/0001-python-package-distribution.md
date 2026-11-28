# ADR 0001: Standard Python package distribution
Status: accepted. TraceNest ships as a PEP 517 package (hatchling) with a `tracenest` console script. The SDK is stdlib-only; server/CLI dependencies are normal dependencies; framework integrations are optional extras. Rationale: one `pip install`, no extra runtimes.
