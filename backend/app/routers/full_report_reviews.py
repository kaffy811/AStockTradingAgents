"""Internal G1 review API; administrator status never implies review permission."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.services.full_report.review_contracts import ReviewRequest, Role, RoleChange, TargetKind
from app.services.full_report import reviews

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/internal/full-report-reviews", tags=["internal-g1-review"])


async def _transaction(db: AsyncSession, operation: Callable[[], Awaitable[dict[str, Any]]]) -> Any:
    try:
        async with asyncio.timeout(20):
            async with db.begin():
                result = await operation()
        return result
    except reviews.ReviewError as exc:
        return JSONResponse(status_code=exc.status, content={"error": exc.code})
    except TimeoutError:
        log.warning("G1 review deadline exceeded; caller must recover with its existing request key")
        return JSONResponse(status_code=503, content={"error": "REVIEW_DEADLINE_EXCEEDED"})
    except SQLAlchemyError as exc:
        # SQLAlchemy exception text can contain annotation/statement parameters.
        # Keep diagnostic type/state without copying review contents to logs.
        log.error("G1 review database operation failed type=%s sqlstate=%s",
                  type(exc).__name__, getattr(getattr(exc, "orig", None), "sqlstate", None))
        return JSONResponse(status_code=503, content={"error": "REVIEW_DATABASE_UNAVAILABLE"})


@router.get("/me")
async def my_roles(user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Any:
    async def read() -> dict[str, Any]:
        account, roles = await reviews.authorize(db, user.id)
        return {"user_id": str(account.id), "roles": sorted(roles), "can_manage_roles": account.is_admin}
    return await _transaction(db, read)


@router.post("/users/{subject}/roles/{role}")
async def role_change(
    subject: UUID, role: Role, body: RoleChange,
    user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Any:
    return await _transaction(db, lambda: reviews.change_role(db, user.id, subject, role, body))


@router.get("/users/{subject}/roles")
async def user_roles(
    subject: UUID, user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Any:
    async def read() -> dict[str, Any]:
        account, _ = await reviews.authorize(db, user.id)
        if not account.is_admin:
            raise reviews.ReviewError("REVIEW_ADMIN_REQUIRED", 403)
        from sqlalchemy import select
        from app.models.full_report_review import EvidenceReviewRoleEvent
        events = (await db.scalars(select(EvidenceReviewRoleEvent).where(
            EvidenceReviewRoleEvent.subject_id == subject,
        ).order_by(EvidenceReviewRoleEvent.role, EvidenceReviewRoleEvent.sequence))).all()
        return {"roles": sorted(await reviews.roles_for(db, subject)),
                "events": [reviews.role_event_view(event) for event in events]}
    return await _transaction(db, read)


@router.get("/builds/{build_id}/targets/{kind}/{target}")
async def target_pack(
    kind: TargetKind, build_id: str = Path(pattern=r"^[a-f0-9]{64}$"), target: str = Path(min_length=1, max_length=100),
    page: list[int] = Query(default=[], max_length=8),
    user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Any:
    return await _transaction(db, lambda: reviews.review_pack(db, user.id, build_id, kind, target, page))


@router.post("/builds/{build_id}/targets/{kind}/{target}/records")
async def create_record(
    kind: TargetKind, body: ReviewRequest, build_id: str = Path(pattern=r"^[a-f0-9]{64}$"),
    target: str = Path(min_length=1, max_length=100),
    user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Any:
    return await _transaction(db, lambda: reviews.append_review(db, user.id, build_id, kind, target, body))


@router.get("/builds/{build_id}/targets/{kind}/{target}/records")
async def records(
    kind: TargetKind, build_id: str = Path(pattern=r"^[a-f0-9]{64}$"), target: str = Path(min_length=1, max_length=100),
    after: int = Query(default=0, ge=0), limit: int = Query(default=100, ge=1, le=100),
    user: AuthPrincipal = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> Any:
    return await _transaction(db, lambda: reviews.review_history(db, user.id, build_id, kind, target, after=after, limit=limit))
