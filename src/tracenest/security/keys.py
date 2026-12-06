"""Project-scoped API keys. Only SHA-256 hashes are stored."""

from __future__ import annotations

import hashlib
import hmac
import secrets

PREFIX = "tn_"
# ``ingest`` is the write scope (events, evaluations, replays); ``read`` is query access.
VALID_SCOPES = frozenset({"ingest", "read"})


def generate_key() -> tuple[str, str]:
    """Return (plaintext_key, sha256_hex). The plaintext is shown once."""
    key = PREFIX + secrets.token_urlsafe(32)
    return key, hash_key(key)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)
