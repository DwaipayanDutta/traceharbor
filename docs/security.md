# Security and privacy

- **Network**: binds to 127.0.0.1. Other hosts need `--allow-remote`; the server then requires `Authorization: Bearer tn_...` project API keys (scopes `ingest`, `read`), rate-limits per key, and isolates projects (cross-project access returns 404/403).
- **Keys**: only SHA-256 hashes stored; plaintext shown once.
- **Admin operations** (create projects/keys, settings, delete traces) are local-admin only; project keys cannot perform them.
- **Redaction**: default-on, client and server side; key-suffix and value-pattern based. Best effort - it cannot recognise arbitrary secrets; use `capture_inputs=False` for sensitive code paths. Exports are re-redacted by default.
- **Bundles are data**: strict validation, size-limited, never executed, no pickle anywhere.
- **Storage**: server-generated artifact keys, path-containment checks, MIME allow-list (`application/json`, `text/plain`), SHA-256 verification on read.
- **SQL**: SQLAlchemy parameterised queries; LIKE wildcards escaped.
- **Logs**: headers and payloads are never logged.
- **Shutdown endpoint** requires a per-run secret kept in a 0600 PID file.
- **Telemetry**: none.
Known gaps: no TLS (put a reverse proxy in front if exposed), no dependency/secret scanning pipeline yet, Windows file-permission semantics for the PID file are not enforced.
