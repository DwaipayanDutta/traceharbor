"""Pure-ASGI middleware: request IDs, early request-size rejection, access log.

Headers (notably ``Authorization``) are never logged.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("tracenest.access")
_RID = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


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
