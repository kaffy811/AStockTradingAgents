"""Protected, read-only Beta publications. Internal jobs keep their own guards."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends

from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.routers.full_report_analysis import _response
from app.services.full_report import beta_store

router = APIRouter(prefix="/api/v1/full-analysis-beta", tags=["full-analysis-beta"])


@router.get("")
async def catalog(user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(beta_store.catalog(user.id))


@router.get("/{publication_id}")
async def read(publication_id: UUID, user: AuthPrincipal = Depends(get_current_user)) -> Any:
    return await _response(beta_store.read_release(user.id, publication_id))
