# CLI

| Command | Purpose |
|---|---|
| `tracenest start [--host --port --data-dir --no-browser --detach --log-level --allow-remote]` | run server + UI |
| `tracenest stop [--force]` | stop the managed server (authenticated HTTP shutdown; never signals unrelated PIDs) |
| `tracenest status` / `doctor` | state / diagnostics (exit 1 on failure) |
| `tracenest config show` / `config set KEY VALUE` | e.g. `config set redaction.enabled false` |
| `tracenest projects list` / `projects create NAME` | |
| `tracenest traces list [--project --status --limit --json]` / `show ID` / `compare A B [--json]` / `export ID [-o FILE\|-] [-f json\|markdown\|pytest] [--no-redact]` / `delete ID [-y]` / `prune --days N` | |
| `tracenest import FILE [--project]` | import a bundle (validated, never executed) |
| `tracenest keys create PROJECT [--scope ingest --scope read]` | API key for remote ingestion (shown once) |
| `tracenest version` | |

All data commands accept `--data-dir` (or `TRACENEST_DATA_DIR`) and work without a running server.
