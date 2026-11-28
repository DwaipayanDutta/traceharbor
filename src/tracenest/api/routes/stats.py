from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from tracenest.api.dependencies import PrincipalDep, SessionDep, require
from tracenest.api.errors import ApiError
from tracenest.core import analytics
from tracenest.storage.models import Project

router = APIRouter(prefix="/api/v1/stats", tags=["analytics"], dependencies=[require("read")])


def _filters(principal, project, environment, started_after, started_before, status=None):  # type: ignore[no-untyped-def]
    return analytics.Filters(project_ids=principal.visible_project_ids, project=project, environment=environment,
                             started_after=started_after, started_before=started_before, status=status)


@router.get("/overview")
def overview(session: SessionDep, principal: PrincipalDep, project: str | None = None, environment: str | None = None,
             started_after: datetime | None = None, started_before: datetime | None = None,
             status: str | None = Query(None, pattern="^(running|ok|error|cancelled)$")) -> dict:
    return analytics.overview(session, _filters(principal, project, environment, started_after, started_before, status))


@router.get("/timeseries")
def timeseries(session: SessionDep, principal: PrincipalDep, bucket: str = Query("hour", pattern="^(hour|day)$"),
               project: str | None = None, environment: str | None = None,
               started_after: datetime | None = None, started_before: datetime | None = None) -> dict:
    f = _filters(principal, project, environment, started_after, started_before)
    return {"bucket": bucket, "items": analytics.timeseries(session, f, bucket)}


@router.get("/tools")
def tools(session: SessionDep, principal: PrincipalDep, project: str | None = None, environment: str | None = None,
          started_after: datetime | None = None, started_before: datetime | None = None) -> dict:
    return {"items": analytics.tools(session, _filters(principal, project, environment, started_after, started_before))}


@router.get("/tools/detail")
def tool_detail(request: Request, session: SessionDep, principal: PrincipalDep, name: str = Query(..., max_length=256),
                project: str | None = None, environment: str | None = None) -> dict:
    d = analytics.tool_detail(session, request.app.state.artifacts,
                              _filters(principal, project, environment, None, None), name)
    if d is None:
        raise ApiError(404, "not_found", "Tool not found")
    return d


@router.get("/models")
def models(session: SessionDep, principal: PrincipalDep, project: str | None = None, environment: str | None = None,
           started_after: datetime | None = None, started_before: datetime | None = None) -> dict:
    return {"items": analytics.models(session, _filters(principal, project, environment, started_after, started_before))}


@router.get("/agents")
def agents(session: SessionDep, principal: PrincipalDep, project: str | None = None, environment: str | None = None,
           started_after: datetime | None = None, started_before: datetime | None = None) -> dict:
    return {"items": analytics.agents(session, _filters(principal, project, environment, started_after, started_before))}


@router.get("/facets")
def facets(session: SessionDep, principal: PrincipalDep, project: str | None = None) -> dict:
    out = analytics.facets(session, _filters(principal, project, None, None, None))
    stmt = select(Project.slug).order_by(Project.slug)
    vis = principal.visible_project_ids
    if vis is not None:
        stmt = stmt.where(Project.id.in_(vis))
    out["projects"] = list(session.scalars(stmt))
    return out
