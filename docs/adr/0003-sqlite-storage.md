# ADR 0003: SQLite by default
Status: accepted. SQLite (WAL, FK on, busy_timeout) + Alembic migrations run at startup; large payloads are gzip artifacts on disk. PostgreSQL is supported by configuration (`database_url`) via the `postgres` extra but is untested so far. Aggregates are denormalised on `traces` for fast listing.
