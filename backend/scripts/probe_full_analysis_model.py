"""One small ledgered Schema probe in the synthetic, private acceptance database.

No automatic retry. Reusing --request-key reads the existing outcome only.
No financial source text, account identifiers or secrets enter the model prompt.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
from uuid import UUID
from pydantic import ValidationError

from sqlalchemy import select
from sqlalchemy.engine import make_url

ACTOR = UUID('a4ce19d1-ff30-43dc-8b74-6765dd583ff1')
log = logging.getLogger(__name__)


async def probe(request_key: UUID, output: Path) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.models.full_report_evidence import ReportEvidenceBuild, ReportRevision
    from app.models.user import User
    from app.services.full_report import analysis_store as store
    from app.services.full_report.analysis_contracts import StartAnalysis, SupportReview
    from app.services.full_report.analysis_model import generate
    from app.services.full_report.reviews import ReviewError

    try:
        async with AsyncSessionLocal() as db:
            users = (await db.scalars(select(User))).all()
            if len(users) != 1 or users[0].id != ACTOR or users[0].email != 'full-analysis@test.invalid':
                raise ValueError('SYNTHETIC_ACCOUNT_DATABASE_REQUIRED')
            build = await db.scalar(select(ReportEvidenceBuild).join(ReportRevision).where(
                ReportRevision.report_id == 92002).order_by(ReportRevision.created_at.desc()).limit(1))
            if build is None:
                raise ValueError('FROZEN_QUARTER_BUILD_REQUIRED')
            build_id = build.build_id
        registered = await store.create_run(ACTOR, StartAnalysis(build_id=build_id, request_key=request_key), diagnostic=True)
        run_id = UUID(registered['run_id'])
        if registered['status'] == 'queued' and registered['generation'] == 0:
            run = await store.claim_job('single-controlled-schema-probe', only_run_id=run_id)
            if run is None:
                raise ValueError('PROBE_JOB_NOT_EXCLUSIVE')
            await store.checkpoint(run.id, run.generation, 'diagnostic:purpose', {
                'purpose': 'one low-output Schema channel probe; not financial analysis', 'max_output_tokens': 512})
            try:
                result = await generate(run, 'support:registered-small-probe', [
                    {'role': 'system', 'content': 'Return only the JSON object matching the supplied schema. This is a transport check. No tools or financial analysis.'},
                    {'role': 'user', 'content': json.dumps({'decisions': [], 'probe_id':str(request_key)})}], max_tokens=512)
                parsed = SupportReview.model_validate(result)
                if parsed.decisions:
                    raise ReviewError('DIAGNOSTIC_SCHEMA_UNEXPECTED_CONTENT')
                await store.checkpoint(run.id, run.generation, 'diagnostic:outcome', {'schema_valid': True})
                await store.cancel_run(ACTOR, run.id)  # Not a full-analysis result.
            except ReviewError as exc:
                await store.finish(run.id, run.generation, 'failed', code=exc.code, retryable=False,
                                   details=getattr(exc, 'details', None))
            except ValidationError:
                await store.finish(run.id,run.generation,'failed',code='DIAGNOSTIC_SCHEMA_INVALID',retryable=False)
        saved = await store.get_run(ACTOR, run_id)
        data = {k: saved[k] for k in ('run_id', 'status', 'provider', 'model', 'processor_sha256',
                                    'failure_detail', 'model_usage', 'error_code', 'input_sha256')}
        data['purpose'] = 'single registered Schema probe, not report acceptance'
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x') as target:
            json.dump(data, target, ensure_ascii=False, indent=2)
        log.info('Probe persisted run=%s status=%s code=%s', run_id, saved['status'], saved['error_code'])
    finally:
        await async_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request-key', type=UUID, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    url = make_url(os.environ.get('FULL_REPORT_TEST_DATABASE_URL', ''))
    socket = url.query.get('host')
    if (url.drivername != 'postgresql+asyncpg' or url.host is not None or url.password is not None
            or not isinstance(socket, str) or not Path(socket).is_dir()
            or Path(socket).stat().st_mode & 0o077
            or not Path(socket).resolve().is_relative_to('/private/tmp')
            or not Path(socket).parent.name.startswith('panxiao-full-analysis.')):
        raise SystemExit('Owner-only private acceptance PostgreSQL required.')
    if args.output.exists():
        raise SystemExit('Probe output already exists; do not automatically replay.')
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(probe(args.request_key, args.output))


if __name__ == '__main__':
    main()
