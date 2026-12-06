"""Evaluation API — /api/v1/evaluations, /api/v1/datasets, /api/v1/experiments."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select

from tracenest.api.dependencies import PrincipalDep, SessionDep, require
from tracenest.api.errors import ApiError
from tracenest.artifacts.store import ArtifactStore
from tracenest.core import evaluation as eval_engine
from tracenest.schemas.api import (
    DatasetCreate,
    DatasetItemIn,
    DatasetItemOut,
    DatasetOut,
    EvaluationCreate,
    EvaluationOut,
    EvaluationResultOut,
    ExperimentCreate,
    ExperimentOut,
    ExperimentSummary,
)
from tracenest.storage.models import (
    DatasetItem,
    Evaluation,
    EvaluationDataset,
    EvaluationResult,
    Experiment,
    Project,
    Trace,
)

router = APIRouter(tags=["evaluation"])


def _store_dep(request: Request) -> ArtifactStore:
    return request.app.state.artifacts  # type: ignore[no-any-return]


StoreDep = Annotated[ArtifactStore, Depends(_store_dep)]


# ---------------------------------------------------------------------------
# Project-scoped helpers
# ---------------------------------------------------------------------------

def _own_project_id(principal: PrincipalDep) -> str:
    """Return the caller's single project_id (or the first visible one)."""
    vis = principal.visible_project_ids
    if vis is None or not vis:
        from tracenest.storage.models import new_id
        return new_id()  # admin path — project_id comes from query param
    return vis[0]


def _project_id_for(session: SessionDep, principal: PrincipalDep, project_id: str | None) -> str:
    vis = principal.visible_project_ids
    if vis is None:
        # Admin path: resolve project by ID or slug; fall back to default slug.
        slug_or_id = project_id or "default"
        p = session.get(Project, slug_or_id) or session.scalar(
            select(Project).where(Project.slug == slug_or_id)
        )
        if p is None:
            raise ApiError(404, "not_found", f"Project {slug_or_id!r} not found")
        return p.id
    if project_id and project_id not in vis:
        raise ApiError(403, "forbidden", "Cannot access that project")
    return vis[0]


def _own_evaluation(session: SessionDep, principal: PrincipalDep, ev_id: str) -> Evaluation:
    ev = session.get(Evaluation, ev_id)
    if ev is None:
        raise ApiError(404, "not_found", "Evaluator not found")
    vis = principal.visible_project_ids
    if vis is not None and ev.project_id not in vis:
        raise ApiError(404, "not_found", "Evaluator not found")
    return ev


def _own_dataset(session: SessionDep, principal: PrincipalDep, dataset_id: str) -> EvaluationDataset:
    ds = session.get(EvaluationDataset, dataset_id)
    if ds is None:
        raise ApiError(404, "not_found", "Dataset not found")
    vis = principal.visible_project_ids
    if vis is not None and ds.project_id not in vis:
        raise ApiError(404, "not_found", "Dataset not found")
    return ds


def _own_experiment(session: SessionDep, principal: PrincipalDep, exp_id: str) -> Experiment:
    exp = session.get(Experiment, exp_id)
    if exp is None:
        raise ApiError(404, "not_found", "Experiment not found")
    ds = session.get(EvaluationDataset, exp.dataset_id)
    vis = principal.visible_project_ids
    if ds is None or (vis is not None and ds.project_id not in vis):
        raise ApiError(404, "not_found", "Experiment not found")
    return exp


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------

def _result_out(r: EvaluationResult, ev: Evaluation | None) -> EvaluationResultOut:
    details = r.details or {}
    return EvaluationResultOut(
        id=r.id,
        evaluation_id=r.evaluation_id,
        evaluator_name=ev.name if ev else r.evaluation_id,
        evaluator_type=ev.evaluator_type if ev else "unknown",
        trace_id=r.trace_id,
        dataset_item_id=details.get("dataset_item_id"),
        score=r.score,
        passed=bool(details.get("passed", (r.score or 0.0) >= 0.5)),
        reason=str(details.get("reason", "")),
        details={k: v for k, v in details.items()
                 if k not in ("passed", "reason", "dataset_item_id")},
        created_at=r.created_at,
    )


def _experiment_out(session: SessionDep, exp: Experiment) -> ExperimentOut:
    results_rows = list(session.scalars(
        select(EvaluationResult)
        .where(EvaluationResult.experiment_id == exp.id)
        .order_by(EvaluationResult.created_at)
    ))
    # Build evaluator cache for this experiment
    ev_cache: dict[str, Evaluation | None] = {}
    for r in results_rows:
        if r.evaluation_id not in ev_cache:
            ev_cache[r.evaluation_id] = session.get(Evaluation, r.evaluation_id)

    results_out: list[EvaluationResultOut] = [_result_out(row, ev_cache.get(row.evaluation_id)) for row in results_rows]

    # Compute summary
    total = len(results_out)
    pass_count = sum(1 for ro in results_out if ro.passed)
    scores = [ro.score for ro in results_out if ro.score is not None]
    avg_score = sum(scores) / len(scores) if scores else None
    by_ev: dict[str, dict[str, Any]] = {}
    for ro in results_out:
        entry = by_ev.setdefault(ro.evaluation_id, {
            "name": ro.evaluator_name,
            "type": ro.evaluator_type,
            "count": 0, "pass_count": 0, "scores": [],
        })
        entry["count"] += 1
        if ro.passed:
            entry["pass_count"] += 1
        if ro.score is not None:
            entry["scores"].append(ro.score)
    by_ev_out = {
        eid: {
            "name": e["name"], "type": e["type"],
            "count": e["count"],
            "pass_rate": e["pass_count"] / e["count"] if e["count"] else 0.0,
            "avg_score": sum(e["scores"]) / len(e["scores"]) if e["scores"] else None,
        }
        for eid, e in by_ev.items()
    }
    summary = ExperimentSummary(
        total_results=total,
        pass_count=pass_count,
        fail_count=total - pass_count,
        avg_score=avg_score,
        by_evaluator=by_ev_out,
    )

    return ExperimentOut(
        id=exp.id,
        dataset_id=exp.dataset_id,
        name=exp.name,
        configuration=exp.configuration,
        status=exp.status,
        created_at=exp.created_at,
        results=results_out,
        summary=summary,
    )


# Keep Any accessible (imported via schema module already; use inline)
from typing import Any  # noqa: E402


def _dataset_out(session: SessionDep, ds: EvaluationDataset, include_items: bool = True) -> DatasetOut:
    items: list[DatasetItemOut] = []
    if include_items:
        rows = list(session.scalars(
            select(DatasetItem).where(DatasetItem.dataset_id == ds.id).order_by(DatasetItem.id)
        ))
        items = [
            DatasetItemOut(
                id=row.id,
                input=row.input,
                expected_output=row.expected_output,
                metadata=row.meta or {},
            )
            for row in rows
        ]
    item_count = len(items) if include_items else (
        session.scalar(select(func.count()).where(DatasetItem.dataset_id == ds.id)) or 0
    )
    return DatasetOut(
        id=ds.id,
        project_id=ds.project_id,
        name=ds.name,
        version=ds.version,
        created_at=ds.created_at,
        item_count=item_count,
        items=items,
    )


# ---------------------------------------------------------------------------
# Evaluator endpoints  GET/POST /api/v1/evaluations
# ---------------------------------------------------------------------------

@router.post("/api/v1/evaluations", status_code=201, dependencies=[require("read"), require("ingest")])
def create_evaluator(
    body: EvaluationCreate,
    session: SessionDep,
    principal: PrincipalDep,
    project_id: str | None = None,
) -> EvaluationOut:
    """Create a named evaluator configuration."""
    config_error = eval_engine.validate_evaluator_config(
        body.evaluator_type, body.configuration
    )
    if config_error:
        raise ApiError(422, "validation_error", config_error)
    pid = _project_id_for(session, principal, project_id)
    ev = Evaluation(
        project_id=pid,
        name=body.name,
        evaluator_type=body.evaluator_type,
        configuration=body.configuration,
    )
    session.add(ev)
    session.commit()
    return EvaluationOut.model_validate(ev)


@router.get("/api/v1/evaluations", dependencies=[require("read")])
def list_evaluators(
    session: SessionDep,
    principal: PrincipalDep,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    vis = principal.visible_project_ids
    q = select(Evaluation)
    if vis is not None:
        q = q.where(Evaluation.project_id.in_(vis))
    total = session.scalar(select(func.count()).select_from(q.order_by(None).subquery())) or 0
    items = list(session.scalars(q.order_by(Evaluation.created_at.desc()).limit(limit).offset(offset)))
    return {"total": total, "limit": limit, "offset": offset,
            "items": [EvaluationOut.model_validate(e) for e in items]}


@router.get("/api/v1/evaluations/{ev_id}", dependencies=[require("read")])
def get_evaluator(ev_id: str, session: SessionDep, principal: PrincipalDep) -> EvaluationOut:
    return EvaluationOut.model_validate(_own_evaluation(session, principal, ev_id))


@router.delete("/api/v1/evaluations/{ev_id}", status_code=204, dependencies=[require("read"), require("ingest")])
def delete_evaluator(ev_id: str, session: SessionDep, principal: PrincipalDep) -> None:
    ev = _own_evaluation(session, principal, ev_id)
    session.delete(ev)
    session.commit()


# ---------------------------------------------------------------------------
# Dataset endpoints  GET/POST /api/v1/datasets
# ---------------------------------------------------------------------------

@router.post("/api/v1/datasets", status_code=201, dependencies=[require("read"), require("ingest")])
def create_dataset(
    body: DatasetCreate,
    session: SessionDep,
    principal: PrincipalDep,
    project_id: str | None = None,
) -> DatasetOut:
    """Create a dataset with an optional initial set of items."""
    pid = _project_id_for(session, principal, project_id)
    ds = EvaluationDataset(project_id=pid, name=body.name)
    session.add(ds)
    session.flush()
    for item in body.items:
        session.add(DatasetItem(
            dataset_id=ds.id,
            input=item.input,
            expected_output=item.expected_output,
            meta=item.metadata,
        ))
    session.commit()
    return _dataset_out(session, ds)


@router.get("/api/v1/datasets", dependencies=[require("read")])
def list_datasets(
    session: SessionDep,
    principal: PrincipalDep,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    vis = principal.visible_project_ids
    q = select(EvaluationDataset)
    if vis is not None:
        q = q.where(EvaluationDataset.project_id.in_(vis))
    total = session.scalar(select(func.count()).select_from(q.order_by(None).subquery())) or 0
    rows = list(session.scalars(q.order_by(EvaluationDataset.created_at.desc()).limit(limit).offset(offset)))
    return {"total": total, "limit": limit, "offset": offset,
            "items": [_dataset_out(session, ds, include_items=False) for ds in rows]}


@router.get("/api/v1/datasets/{dataset_id}", dependencies=[require("read")])
def get_dataset(dataset_id: str, session: SessionDep, principal: PrincipalDep) -> DatasetOut:
    ds = _own_dataset(session, principal, dataset_id)
    return _dataset_out(session, ds)


@router.post("/api/v1/datasets/{dataset_id}/items", status_code=201, dependencies=[require("read"), require("ingest")])
def add_dataset_item(
    dataset_id: str,
    body: DatasetItemIn,
    session: SessionDep,
    principal: PrincipalDep,
) -> DatasetItemOut:
    """Append a single item to an existing dataset."""
    _own_dataset(session, principal, dataset_id)
    item = DatasetItem(
        dataset_id=dataset_id,
        input=body.input,
        expected_output=body.expected_output,
        meta=body.metadata,
    )
    session.add(item)
    session.commit()
    return DatasetItemOut(
        id=item.id,
        input=item.input,
        expected_output=item.expected_output,
        metadata=item.meta or {},
    )


@router.delete("/api/v1/datasets/{dataset_id}", status_code=204, dependencies=[require("read"), require("ingest")])
def delete_dataset(dataset_id: str, session: SessionDep, principal: PrincipalDep) -> None:
    ds = _own_dataset(session, principal, dataset_id)
    session.delete(ds)
    session.commit()


# ---------------------------------------------------------------------------
# Experiment endpoints  POST /api/v1/experiments,  GET /api/v1/experiments
# ---------------------------------------------------------------------------

@router.post("/api/v1/experiments", status_code=201, dependencies=[require("read"), require("ingest")])
def create_experiment(
    body: ExperimentCreate,
    session: SessionDep,
    principal: PrincipalDep,
    store: StoreDep,
) -> ExperimentOut:
    """Create and immediately run an experiment.

    Evaluators are applied to each dataset item.  When ``trace_ids`` is
    provided they are paired by index with dataset items so that the
    evaluators can compare actual trace output against expected values.
    """
    _own_dataset(session, principal, body.dataset_id)
    # Verify evaluators are visible
    vis = principal.visible_project_ids
    # Cross-project trace leak prevention (TH-003): project-scoped keys may only
    # evaluate traces that belong to their own project.
    if vis is not None and body.trace_ids:
        for tid in body.trace_ids:
            t = session.get(Trace, tid)
            if t is None or t.project_id not in vis:
                raise ApiError(404, "not_found", f"Trace {tid!r} not found")
    for eid in body.evaluator_ids:
        ev = session.get(Evaluation, eid)
        if ev is None or (vis is not None and ev.project_id not in vis):
            raise ApiError(404, "not_found", f"Evaluator {eid!r} not found")

    configuration = {
        **body.configuration,
        "evaluator_ids": body.evaluator_ids,
        "trace_ids": body.trace_ids,
    }
    exp = Experiment(
        dataset_id=body.dataset_id,
        name=body.name,
        configuration=configuration,
        status="running",
    )
    session.add(exp)
    session.flush()

    eval_engine.run_experiment(session, store, exp)
    session.commit()

    return _experiment_out(session, exp)


@router.get("/api/v1/experiments", dependencies=[require("read")])
def list_experiments(
    session: SessionDep,
    principal: PrincipalDep,
    dataset_id: str | None = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> dict[str, Any]:
    vis = principal.visible_project_ids
    q = select(Experiment).join(
        EvaluationDataset, EvaluationDataset.id == Experiment.dataset_id
    )
    if vis is not None:
        q = q.where(EvaluationDataset.project_id.in_(vis))
    if dataset_id:
        q = q.where(Experiment.dataset_id == dataset_id)
    total = session.scalar(select(func.count()).select_from(q.order_by(None).subquery())) or 0
    rows = list(session.scalars(q.order_by(Experiment.created_at.desc()).limit(limit).offset(offset)))
    # Return lightweight list (no results)
    items = [
        {
            "id": exp.id, "dataset_id": exp.dataset_id, "name": exp.name,
            "status": exp.status, "created_at": exp.created_at.isoformat(),
            "configuration": exp.configuration,
        }
        for exp in rows
    ]
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/api/v1/experiments/{experiment_id}", dependencies=[require("read")])
def get_experiment(
    experiment_id: str,
    session: SessionDep,
    principal: PrincipalDep,
) -> ExperimentOut:
    """Get an experiment with full results and summary."""
    exp = _own_experiment(session, principal, experiment_id)
    return _experiment_out(session, exp)
