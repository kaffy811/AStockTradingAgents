"""Commit confirmed usage and every reserved quota adjustment atomically, once."""
from __future__ import annotations

from datetime import timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.full_report_analysis import FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisQuotaSettlement, FullAnalysisRun
from app.services.full_report.reviews import ReviewError


async def reconcile(db: AsyncSession, call: FullAnalysisModelCall, *, verified_legacy_buckets: list[str] | None = None) -> bool:
    """Caller holds the call lock. Unknown/missing usage is never refunded.

    Legacy buckets are accepted only by the isolated verifier after checking
    complete ledger conservation; runtime requires persisted reservation buckets.
    """
    if call.status != "succeeded" or (call.provider_metadata or {}).get("cache_from_call_id"):
        return False
    usage = call.used_tokens
    if type(usage) is not int or usage < 0:
        return False
    if await db.get(FullAnalysisQuotaSettlement, call.id):
        return False
    buckets = (call.provider_metadata or {}).get("reservation_buckets") or verified_legacy_buckets
    if not buckets or len(buckets) not in {3, 4} or len(set(buckets)) != len(buckets):
        raise ReviewError("ANALYSIS_RESERVATION_BUCKETS_UNAVAILABLE")
    run = await db.get(FullAnalysisRun, call.run_id)
    phase = run.input_bundle.get('execution_limits', {}).get('phase_policy')
    phase_buckets = [b for b in buckets if b.startswith('phase:')]
    if phase_buckets != ([f"phase:{phase['id']}"] if phase else []):
        raise ReviewError("ANALYSIS_RESERVATION_BUCKETS_INVALID")
    if (not any(b.startswith(f"account:{run.owner_id}:") for b in buckets)
            or f"run:{run.id}" not in buckets or not any(b.startswith("global:") for b in buckets)):
        raise ReviewError("ANALYSIS_RESERVATION_BUCKETS_INVALID")
    delta = usage - call.reserved_tokens
    for bucket in sorted(buckets):
        quota = await db.scalar(select(FullAnalysisQuota).where(FullAnalysisQuota.bucket == bucket).with_for_update())
        if quota is None or quota.tokens + delta < 0:
            raise ReviewError("ANALYSIS_QUOTA_LEDGER_CONSERVATION_FAILURE")
        quota.tokens += delta
    db.add(FullAnalysisQuotaSettlement(call_id=call.id, reserved_tokens=call.reserved_tokens,
        charged_tokens=usage, buckets=buckets,
        source="confirmed_provider_usage" if not verified_legacy_buckets else "isolated_verified_legacy_ledger"))
    return True
