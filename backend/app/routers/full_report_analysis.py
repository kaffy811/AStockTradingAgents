"""Authenticated development-only full-report API. No public completion route."""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import AsyncSessionLocal
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.models.full_report_evidence import ReportEvidenceBuild, ReportRevision
from app.services.full_report import analysis_store as store
from app.services.full_report.analysis_contracts import Followup, StartAnalysis
from app.services.full_report.reviews import ReviewError
from app.services.full_report.readiness import g1_readiness
from app.services.full_report.template_releases import ActivateTemplate, activate

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/internal/full-analyses", tags=["internal-full-analysis"])


async def _response(operation: Any) -> Any:
    try:
        async with asyncio.timeout(60):
            result = await operation
        return JSONResponse(content=jsonable_encoder(result), headers={"Cache-Control": "no-store", "Vary": "Authorization"})
    except ReviewError as exc:
        return JSONResponse(status_code=exc.status, content={"error_code": exc.code}, headers={"Cache-Control": "no-store"})
    except (SQLAlchemyError, TimeoutError) as exc:
        log.warning("Internal full analysis API unavailable type=%s", type(exc).__name__)
        return JSONResponse(status_code=503, content={"error_code": "ANALYSIS_SERVICE_UNAVAILABLE"}, headers={"Cache-Control": "no-store"})


@router.get("/catalog")
async def catalog(user: AuthPrincipal = Depends(get_current_user)) -> Any:
    async def read() -> dict[str, Any]:
        async with AsyncSessionLocal.begin() as db:
            await store.bounded(db)
            await store.require_developer(db, user.id)
            rows = (await db.execute(select(ReportEvidenceBuild, ReportRevision).join(
                ReportRevision, ReportRevision.revision_id == ReportEvidenceBuild.revision_id)
                .order_by(ReportRevision.created_at.desc()).limit(100))).all()
            return {"audience": "internal", "release_eligible": False, "items": [
                {"build_id": b.build_id, "physical_pages": b.physical_pages,
                 "template": b.template, "template_version": b.template_version,
                 "identity": r.metadata_snapshot} for b, r in rows]}
    return await _response(read())


@router.post("")
async def start(body: StartAnalysis, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(store.create_run(user.id, body))


@router.post("/template-releases")
async def activate_template(body: ActivateTemplate, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    async def write() -> dict[str, Any]:
        async with AsyncSessionLocal.begin() as db:
            return await activate(db, user.id, body)
    return await _response(write())


@router.get("/builds/{build_id}/readiness")
async def readiness(build_id: str, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    async def read() -> dict[str, Any]:
        async with AsyncSessionLocal.begin() as db:
            await store.bounded(db)
            await store.require_developer(db, user.id)
            return await g1_readiness(db, build_id)
    return await _response(read())


@router.get("/{run_id}")
async def status(run_id: UUID, after: int = Query(default=0, ge=0), user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(store.get_run(user.id, run_id, after=after))


@router.post("/{run_id}/cancel")
async def cancel(run_id: UUID, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(store.cancel_run(user.id, run_id))


@router.post("/{run_id}/retry")
async def retry(run_id: UUID, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(store.retry_run(user.id, run_id))


@router.post("/{run_id}/followups")
async def followup(run_id: UUID, body: Followup, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(store.create_followup(user.id, run_id, body))


@router.get("/{run_id}/automated-readiness")
async def automated_readiness(run_id: UUID, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    from app.services.full_report import beta_store

    async def read() -> dict[str, Any]:
        async with AsyncSessionLocal.begin() as db:
            await beta_store.bounded(db)
            run = await store.owned(db, user.id, run_id)
            return await beta_store.compute(db, run, None)
    return await _response(read())
