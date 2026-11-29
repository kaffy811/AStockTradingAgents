"""Authenticated private pilot jobs, separate from administrator/publication APIs."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.services.full_report import user_jobs
from app.services.full_report.analysis_contracts import Followup, StartAnalysis
from app.services.full_report.reviews import ReviewError

log = logging.getLogger(__name__)
router = APIRouter(prefix='/api/v1/full-reports', tags=['private-full-reports'])


async def response(operation: Awaitable[dict[str, Any]]) -> JSONResponse:
    headers = {'Cache-Control': 'no-store', 'Vary': 'Authorization'}
    try:
        async with asyncio.timeout(60):
            result = await operation
        return JSONResponse(content=jsonable_encoder(result), headers=headers)
    except ReviewError as exc:
        return JSONResponse(status_code=exc.status, content={'error_code': exc.code}, headers=headers)
    except (SQLAlchemyError, TimeoutError) as exc:
        log.warning('Private report operation stopped type=%s', type(exc).__name__)
        return JSONResponse(status_code=503, content={'error_code': 'USER_ANALYSIS_SERVICE_UNAVAILABLE'}, headers=headers)


@router.get('')
async def catalog(user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.catalog(user.id))


@router.post('/jobs')
async def start(body: StartAnalysis, user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.start(user.id, body))


@router.get('/jobs/{job_id}')
async def read(job_id: UUID, after: int = Query(default=0, ge=0), user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.read(user.id, job_id, after=after))


@router.post('/jobs/{job_id}/cancel')
async def cancel(job_id: UUID, user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.cancel(user.id, job_id))


@router.post('/jobs/{job_id}/retry')
async def retry(job_id: UUID, body: user_jobs.RetryJob, user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.retry(user.id, job_id, body))


@router.post('/jobs/{job_id}/questions')
async def question(job_id: UUID, body: user_jobs.UserQuestion, user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.ask(user.id, body, parent_job_id=job_id))


@router.post('/publications/{publication_id}/questions')
async def published_question(publication_id: UUID, body: user_jobs.UserQuestion, user: AuthPrincipal = Depends(get_current_user)) -> JSONResponse:
    return await response(user_jobs.ask(user.id, body, publication_id=publication_id))
