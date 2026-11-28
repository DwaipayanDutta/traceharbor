from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from tracenest.api.dependencies import PrincipalDep, require
from tracenest.api.errors import ApiError
from tracenest.schemas.events import IngestRequest, IngestResponse

router = APIRouter(prefix="/api/v1", tags=["ingest"])


async def read_limited(request: Request, limit: int) -> bytes:
    """Read the body while enforcing a hard size limit (also for chunked uploads)."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise ApiError(413, "payload_too_large", f"Request body exceeds {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/ingest/events", response_model=IngestResponse, dependencies=[require("ingest")])
async def ingest_events(request: Request, principal: PrincipalDep) -> IngestResponse:
    st = request.app.state
    raw = await read_limited(request, st.settings.max_request_bytes)
    try:
        req = IngestRequest.model_validate_json(raw)
    except ValidationError as exc:
        details = [{"loc": [str(x) for x in e["loc"]][:6], "msg": e["msg"]} for e in exc.errors()[:20]]
        raise ApiError(422, "validation_error", "Invalid ingestion request", details) from exc
    result = await run_in_threadpool(
        st.ingestion.ingest, req,
        restrict_project_id=None if principal.admin else principal.project_id,
        auto_create_project=not st.settings.auth_required,
    )
    if result.touched_traces:
        st.bus.publish({"type": "traces.updated", "project_id": result.project_id,
                        "trace_ids": sorted(result.touched_traces)[:100]})
    return IngestResponse(accepted=result.accepted, duplicates=result.duplicates, rejected=result.rejected)
