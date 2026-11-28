from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from tracenest.api.dependencies import PrincipalDep, require

router = APIRouter(prefix="/api/v1", tags=["stream"])


@router.get("/stream", dependencies=[require("read")])
async def stream(request: Request, principal: PrincipalDep) -> StreamingResponse:
    """Server-Sent Events: ``traces.updated`` messages as spans are ingested."""
    bus = request.app.state.bus
    q = bus.subscribe()
    vis = principal.visible_project_ids

    async def gen() -> AsyncIterator[str]:
        try:
            yield "retry: 2000\n\n: connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=10)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if msg is None:
                    break
                if vis is not None and msg.get("project_id") not in vis:
                    continue
                yield f"event: {msg['type']}\ndata: {json.dumps(msg)}\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
