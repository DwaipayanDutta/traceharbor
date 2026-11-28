"""FastAPI dependencies: settings, database, authentication, rate limiting."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from tracenest.config import Settings
from tracenest.security.keys import hash_key
from tracenest.storage.models import APIKey, Project, utcnow


@dataclass
class Principal:
    admin: bool = False
    project_id: str | None = None
    scopes: set[str] = field(default_factory=set)

    def can(self, scope: str) -> bool:
        return self.admin or scope in self.scopes

    @property
    def visible_project_ids(self) -> list[str] | None:
        """``None`` means unrestricted."""
        return None if self.admin else [self.project_id or ""]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings  # type: ignore[no-any-return]


def get_session(request: Request):  # type: ignore[no-untyped-def]
    with request.app.state.db.session() as s:
        yield s


SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


class _RateLimiter:
    """Token bucket per caller; only active when authentication is required."""

    def __init__(self) -> None:
        self._b: dict[str, tuple[float, float]] = {}

    def allow(self, key: str, per_minute: int) -> bool:
        now = time.monotonic()
        rate = per_minute / 60.0
        tokens, last = self._b.get(key, (float(per_minute), now))
        tokens = min(float(per_minute), tokens + (now - last) * rate)
        if tokens < 1:
            self._b[key] = (tokens, now)
            return False
        self._b[key] = (tokens - 1, now)
        if len(self._b) > 10_000:
            self._b.clear()
        return True


_limiter = _RateLimiter()


def get_principal(request: Request, settings: SettingsDep, session: SessionDep) -> Principal:
    if not settings.auth_required:
        return Principal(admin=True, scopes={"ingest", "read", "admin"})
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Authentication required: send 'Authorization: Bearer <api key>'",
                            headers={"WWW-Authenticate": "Bearer"})
    h = hash_key(token.strip())
    if not _limiter.allow(h, settings.rate_limit_per_minute):
        raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "5"})
    key = session.scalar(select(APIKey).where(APIKey.key_hash == h, APIKey.revoked_at.is_(None)))
    if key is None or not session.get(Project, key.project_id):
        raise HTTPException(401, "Invalid or revoked API key", headers={"WWW-Authenticate": "Bearer"})
    return Principal(admin=False, project_id=key.project_id, scopes=set(key.scopes or []))


PrincipalDep = Annotated[Principal, Depends(get_principal)]


def require(scope: str):  # type: ignore[no-untyped-def]
    def _dep(p: PrincipalDep) -> Principal:
        if not p.can(scope):
            raise HTTPException(403, f"API key lacks the '{scope}' scope")
        return p

    return Depends(_dep)


def now():  # type: ignore[no-untyped-def]
    return utcnow()
