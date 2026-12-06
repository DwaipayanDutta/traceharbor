"""Pure-ASGI middleware: request IDs, early request-size rejection, access log.

Headers (notably ``Authorization``) are never logged.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import time
import uuid
from collections.abc import Callable
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tracenest.config import Settings

log = logging.getLogger("tracenest.access")
_RID = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _hostname(value: str) -> str | None:
    try:
        return urlsplit("//" + value.strip()).hostname
    except ValueError:
        return None


class HostGuardMiddleware:
    """Protects the unauthenticated localhost mode against DNS rebinding and cross-site writes."""

    def __init__(self, app: ASGIApp, settings_getter: Callable[[], Settings]) -> None:
        self.app = app
        self._settings = settings_getter

    def _name_allowed(self, name: str | None, extra: list[str]) -> bool:
        if not name:
            return False
        name = name.lower()
        if name == "localhost" or name.endswith(".localhost") or name in extra:
            return True
        try:
            ipaddress.ip_address(name)
        except ValueError:
            return False
        return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        st = self._settings()
        if scope["type"] != "http" or not st.is_local_bind or st.auth_required:
            await self.app(scope, receive, send)
            return
        extra = [h.lower() for h in st.allowed_hosts]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        problem = None
        if not self._name_allowed(_hostname(headers.get("host", "")), extra):
            problem = "Host header is not allowed (see 'allowed_hosts' in the configuration)"
        elif scope["method"] not in _SAFE_METHODS and "origin" in headers:
            origin = headers["origin"]
            if origin == "null" or not self._name_allowed(_hostname(origin.split("://", 1)[-1]), extra):
                problem = "Cross-origin write requests are not allowed"
        if problem is None:
            await self.app(scope, receive, send)
            return
        rid = scope.get("state", {}).get("request_id")
        body = json.dumps({"error": {"code": "host_not_allowed", "message": problem,
                                     "request_id": rid, "details": None}}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, max_request_bytes_getter) -> None:  # type: ignore[no-untyped-def]
        self.app = app
        self._max = max_request_bytes_getter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        rid = headers.get("x-request-id", "")
        if not _RID.match(rid):
            rid = uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = rid
        start = time.perf_counter()
        status = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", rid.encode()))
            await send(message)

        try:
            cl = headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > self._max():
                body = json.dumps({"error": {"code": "payload_too_large", "request_id": rid,
                                             "message": f"Request body exceeds {self._max()} bytes",
                                             "details": None}}).encode()
                await send_wrapper({"type": "http.response.start", "status": 413,
                                    "headers": [(b"content-type", b"application/json"),
                                                (b"content-length", str(len(body)).encode())]})
                await send_wrapper({"type": "http.response.body", "body": body})
                return
            await self.app(scope, receive, send_wrapper)
        finally:
            path = scope.get("path", "")
            if path.startswith("/api") and path != "/api/v1/stream":
                log.info("request", extra={"method": scope["method"], "path": path, "status": status["code"],
                                           "ms": round((time.perf_counter() - start) * 1000, 1), "request_id": rid})
