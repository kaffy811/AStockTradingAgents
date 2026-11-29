"""One cumulative pilot budget across users, workers and UTC day boundaries."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisQuota, FullAnalysisRun
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError


def policy() -> dict[str, str | int] | None:
    if not settings.full_analysis_phase_id:
        return None
    initial = settings.full_analysis_phase_initial_tokens
    if initial is None or initial > settings.full_analysis_phase_token_cap:
        raise ReviewError('ANALYSIS_PHASE_BASELINE_REQUIRED', 503)
    return {'id': settings.full_analysis_phase_id, 'cap': settings.full_analysis_phase_token_cap,
            'initial_charged_or_held': initial}


async def remaining(db: AsyncSession) -> int:
    selected = policy()
    if selected is None:
        raise ReviewError('ANALYSIS_PHASE_BUDGET_REQUIRED', 503)
    await require_open(db, selected)
    row = await db.get(FullAnalysisQuota, f"phase:{selected['id']}")
    await require_anchor(db, selected, exists=row is not None)
    return int(selected['cap']) - (row.tokens if row else int(selected['initial_charged_or_held']))


async def require_open(db: AsyncSession, selected: dict[str, str | int]) -> None:
    stop = await db.scalar(select(FullAnalysisEvent.id).where(
        FullAnalysisEvent.kind == 'phase_provider_halted',
        FullAnalysisEvent.details['phase_id'].astext == selected['id']).limit(1))
    if stop is not None:
        raise ReviewError('ANALYSIS_PHASE_PROVIDER_HALTED', 503)


async def require_anchor(db: AsyncSession, selected: dict[str, str | int], *, exists: bool) -> None:
    anchor = await db.scalar(select(FullAnalysisEvent).where(
        FullAnalysisEvent.kind == 'phase_budget_initialized',
        FullAnalysisEvent.details['policy']['id'].astext == selected['id']).limit(1))
    if (anchor is None) != (not exists):
        raise ReviewError('ANALYSIS_PHASE_LEDGER_INCOMPLETE', 503)
    if anchor is not None and (anchor.details.get('policy') != selected
            or anchor.details.get('policy_sha256') != digest(selected)):
        raise ReviewError('ANALYSIS_PHASE_POLICY_CHANGED', 503)


async def reservation_bucket(db: AsyncSession, run: FullAnalysisRun) -> tuple[str, int] | None:
    selected = policy()
    frozen = run.input_bundle.get('execution_limits', {}).get('phase_policy')
    if frozen != selected:
        # Legacy internal snapshots without a phase retain their old behavior.
        # A phase-configured worker must regenerate instead of resetting a cap.
        if frozen is not None or selected is not None:
            raise ReviewError('ANALYSIS_PHASE_POLICY_CHANGED', 503)
    if selected is None:
        return None
    bucket = f"phase:{selected['id']}"
    await require_anchor(db, selected, exists=await db.get(FullAnalysisQuota, bucket) is not None)
    inserted = await db.execute(insert(FullAnalysisQuota).values(
        bucket=bucket, tokens=int(selected['initial_charged_or_held']), calls=0,
    ).on_conflict_do_nothing())
    if inserted.rowcount == 1:
        db.add(FullAnalysisEvent(run_id=run.id, generation=run.generation, kind='phase_budget_initialized',
                                details={'policy': selected, 'policy_sha256': digest(selected)}))
    else:
        # Another transaction may have initialized while INSERT waited.
        await require_anchor(db, selected, exists=True)
    # A separate immutable initialization event supplies the historical anchor.
    # We never reset this bucket on a new day, candidate, owner or retry.
    return bucket, int(selected['cap'])
