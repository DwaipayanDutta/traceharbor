"""Sensitive-data redaction shared by the SDK (client side) and server (defense in depth)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

REDACTED = "[REDACTED]"

_DEFAULT_KEYS = (
    "password", "passwd", "secret", "token", "api_key", "apikey", "authorization",
    "cookie", "set_cookie", "private_key", "access_key", "credentials",
)  # fmt: skip

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),  # OpenAI / Anthropic style keys
    re.compile(r"AKIA[0-9A-Z]{16}"),  # AWS access key id
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),  # GitHub tokens
    re.compile(r"xox[baprs]-[A-Za-z0-9\-]{10,}"),  # Slack tokens
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=\-]{16,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
]


class Redactor:
    """Redacts values under sensitive keys and secret-looking strings.

    Key matching is suffix based on the normalised key (``X-Api-Key`` ->
    ``x_api_key``), so ``access_token`` is redacted while token *counts*
    such as ``total_tokens`` are preserved.
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        keys: Iterable[str] | None = None,
        patterns: Iterable[str] | None = None,
        detect_secrets: bool = True,
    ) -> None:
        self.enabled = enabled
        src = keys if keys is not None else _DEFAULT_KEYS
        self.keys = tuple(k.lower().replace("-", "_") for k in src)
        self._patterns: list[re.Pattern[str]] = list(_SECRET_PATTERNS) if detect_secrets else []
        for p in patterns or ():
            try:
                self._patterns.append(re.compile(p))
            except re.error:
                continue  # an invalid user regex must never break the application

    def _key_sensitive(self, key: str) -> bool:
        norm = key.lower().replace("-", "_")
        return any(norm.endswith(k) for k in self.keys)

    def redact_str(self, value: str) -> str:
        for pat in self._patterns:
            value = pat.sub(REDACTED, value)
        return value

    def redact(self, obj: Any, _depth: int = 0) -> Any:
        """Return a redacted copy of an already JSON-compatible structure."""
        if not self.enabled:
            return obj
        if _depth > 12:
            # Never silently pass unexamined structure through (TH-007)
            if isinstance(obj, (dict, list)):
                return "[REDACTED: max depth]"
            return self.redact_str(obj) if isinstance(obj, str) else obj
        if isinstance(obj, dict):
            out: dict[Any, Any] = {}
            for k, v in obj.items():
                if isinstance(k, str) and self._key_sensitive(k) and v not in (None, ""):
                    out[k] = REDACTED
                else:
                    out[k] = self.redact(v, _depth + 1)
            return out
        if isinstance(obj, list):
            return [self.redact(v, _depth + 1) for v in obj]
        if isinstance(obj, str):
            return self.redact_str(obj)
        return obj
