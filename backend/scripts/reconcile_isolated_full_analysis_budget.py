"""Reconcile a private acceptance ledger only after proving all bucket totals.

No quota caps change. Successful responses with confirmed usage release only
their excess reservation. Unknown provider outcomes remain fully charged.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import defaultdict
from datetime import timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import make_url


async def verify(output: Path) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.models.full_report_analysis import FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisQuotaSettlement, FullAnalysisRun
    from app.services.full_report.analysis_quota_settlement import reconcile
    from app.services.full_report.analysis_store import bounded
    from app.services.full_report.parser import digest

    try:
        async with AsyncSessionLocal.begin() as db:
            await bounded(db)
            runs = {r.id: r for r in (await db.scalars(select(FullAnalysisRun))).all()}
            if any(r.status in {"queued", "running"} for r in runs.values()):
                raise ValueError("STOP_ACCEPTANCE_WORKERS_BEFORE_LEGACY_RECONCILIATION")
            calls = (await db.scalars(select(FullAnalysisModelCall).order_by(FullAnalysisModelCall.id).with_for_update())).all()
            previous = {s.call_id: s for s in (await db.scalars(select(FullAnalysisQuotaSettlement))).all()}
            expected_tokens, expected_calls, bindings = defaultdict(int), defaultdict(int), {}
            for call in calls:
                if (call.provider_metadata or {}).get("cache_from_call_id"):
                    continue
                run = runs[call.run_id]
                day = call.created_at.astimezone(timezone.utc).date().isoformat()
                buckets = (call.provider_metadata or {}).get("reservation_buckets") or [f"account:{run.owner_id}:{day}", f"global:{day}", f"run:{run.id}"]
                bindings[call.id] = buckets
                for bucket in buckets:
                    expected_tokens[bucket] += previous[call.id].charged_tokens if call.id in previous else call.reserved_tokens
                    expected_calls[bucket] += 1
            quotas = (await db.scalars(select(FullAnalysisQuota).order_by(FullAnalysisQuota.bucket).with_for_update())).all()
            if {q.bucket:q.tokens for q in quotas} != dict(expected_tokens) or {q.bucket:q.calls for q in quotas} != dict(expected_calls):
                raise ValueError("LEGACY_RESERVATION_CONSERVATION_NOT_PROVEN")
            before = {q.bucket:{"tokens":q.tokens,"calls":q.calls} for q in quotas}
            settled = []
            for call in calls:
                if call.status == "succeeded" and not (call.provider_metadata or {}).get("cache_from_call_id"):
                    if (call.response is None or digest(call.response) != call.response_sha256
                            or call.response.get("usage_tokens") != call.used_tokens):
                        raise ValueError("PROVIDER_USAGE_RESPONSE_BINDING_INVALID")
                    if await reconcile(db, call, verified_legacy_buckets=bindings[call.id]):
                        settled.append({"call_id":str(call.id),"reserved":call.reserved_tokens,"charged":call.used_tokens})
            await db.flush()
            after = {q.bucket:{"tokens":q.tokens,"calls":q.calls} for q in quotas}
            result = {"conservation_proven":True,"before":before,"after":after,"settlements":settled,
                      "unknown_calls_preserved":[str(c.id) for c in calls if c.status in {"uncertain","reserved"}],
                      "quota_caps_changed":False}
        with output.open('x') as target:
            json.dump(result,target,ensure_ascii=False,indent=2)
        print(json.dumps({"settled_calls":len(settled),"unknown_calls_preserved":len(result['unknown_calls_preserved']),"quota_caps_changed":False}))
    finally:
        await async_engine.dispose()


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    url=make_url(os.environ.get('FULL_REPORT_TEST_DATABASE_URL',''))
    socket=url.query.get('host')
    if (url.drivername!='postgresql+asyncpg' or url.host is not None or url.password is not None
            or not isinstance(socket,str) or not Path(socket).is_dir() or Path(socket).stat().st_mode & 0o077
            or not Path(socket).resolve().is_relative_to('/private/tmp')
            or not Path(socket).parent.name.startswith('panxiao-full-analysis.')):
        raise SystemExit('Owner-only isolated local PostgreSQL socket required.')
    os.environ['DATABASE_URL']=os.environ['FULL_REPORT_TEST_DATABASE_URL']
    asyncio.run(verify(args.output))
