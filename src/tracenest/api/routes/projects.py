from __future__ import annotations

import re

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tracenest.api.dependencies import PrincipalDep, SessionDep
from tracenest.api.errors import ApiError
from tracenest.schemas.api import (
    ApiKeyCreate,
    ApiKeyCreated,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
)
from tracenest.security.keys import generate_key
from tracenest.storage.models import APIKey, Project, utcnow

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (s or "project")[:63]


def _find(session, ident: str, principal) -> Project:  # type: ignore[no-untyped-def]
    p = session.get(Project, ident) or session.scalar(select(Project).where(Project.slug == ident))
    vis = principal.visible_project_ids
    if p is None or (vis is not None and p.id not in vis):
        raise ApiError(404, "not_found", "Project not found")
    return p


@router.get("")
def list_projects(session: SessionDep, principal: PrincipalDep, limit: int = Query(50, ge=1, le=200),
                  offset: int = Query(0, ge=0)) -> dict:
    stmt = select(Project)
    if principal.visible_project_ids is not None:
        stmt = stmt.where(Project.id.in_(principal.visible_project_ids))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(stmt.order_by(Project.created_at).limit(limit).offset(offset))
    return {"total": total, "limit": limit, "offset": offset,
            "items": [ProjectOut.model_validate(p).model_dump() for p in rows]}


@router.post("", status_code=201, response_model=ProjectOut)
def create_project(body: ProjectCreate, session: SessionDep, principal: PrincipalDep) -> Project:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Creating projects requires local admin access")
    slug = body.slug or _slugify(body.name)
    if session.scalar(select(Project).where(Project.slug == slug)):
        raise ApiError(409, "conflict", f"Project slug '{slug}' already exists")
    p = Project(name=body.name, slug=slug, description=body.description)
    session.add(p)
    try:
        session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "conflict", "Project already exists") from exc
    return p


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, session: SessionDep, principal: PrincipalDep) -> Project:
    return _find(session, project_id, principal)


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, body: ProjectUpdate, session: SessionDep, principal: PrincipalDep) -> Project:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Updating projects requires local admin access")
    p = _find(session, project_id, principal)
    if body.name is not None:
        p.name = body.name
    if body.description is not None:
        p.description = body.description
    p.updated_at = utcnow()
    return p


@router.post("/{project_id}/api-keys", status_code=201, response_model=ApiKeyCreated)
def create_api_key(project_id: str, body: ApiKeyCreate, session: SessionDep, principal: PrincipalDep) -> ApiKeyCreated:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Managing API keys requires local admin access")
    p = _find(session, project_id, principal)
    bad = set(body.scopes) - {"ingest", "read"}
    if bad:
        raise ApiError(422, "validation_error", f"Unknown scopes: {sorted(bad)}")
    plain, hashed = generate_key()
    k = APIKey(project_id=p.id, key_hash=hashed, scopes=sorted(set(body.scopes)), label=body.label)
    session.add(k)
    session.flush()
    return ApiKeyCreated(id=k.id, key=plain, scopes=k.scopes)


@router.get("/{project_id}/api-keys")
def list_api_keys(project_id: str, session: SessionDep, principal: PrincipalDep) -> dict:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Managing API keys requires local admin access")
    p = _find(session, project_id, principal)
    keys = session.scalars(select(APIKey).where(APIKey.project_id == p.id).order_by(APIKey.created_at))
    return {"items": [{"id": k.id, "label": k.label, "scopes": k.scopes, "created_at": k.created_at,
                       "revoked_at": k.revoked_at} for k in keys]}


@router.delete("/{project_id}/api-keys/{key_id}", status_code=204)
def revoke_api_key(project_id: str, key_id: str, session: SessionDep, principal: PrincipalDep) -> None:
    if not principal.admin:
        raise ApiError(403, "forbidden", "Managing API keys requires local admin access")
    p = _find(session, project_id, principal)
    k = session.get(APIKey, key_id)
    if k is None or k.project_id != p.id:
        raise ApiError(404, "not_found", "API key not found")
    k.revoked_at = utcnow()
