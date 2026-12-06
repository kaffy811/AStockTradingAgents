"""Recheck the fixed corpus under current code without replacing any original."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import make_url


async def recheck(args: argparse.Namespace) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.models.full_report_evidence import ReportEvidenceBuild
    from app.services.full_report.preparation import prepare_report_evidence
    from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT
    baseline = json.loads(args.baseline.read_text())['samples']
    catalog = json.loads(Path('backend/tests/fixtures/full_report_sample_plan.json').read_text())['samples']
    if {s['sample_id']:s['sha256'] for s in baseline} != {s['sample_id']:s['sha256'] for s in catalog} or len(baseline)!=40:
        raise ValueError('FIXED_40_CORPUS_REQUIRED')
    plans = {s['sample_id']:s for s in catalog}
    results = []
    try:
        for old in baseline:
            async with AsyncSessionLocal() as db:
                build = await db.get(ReportEvidenceBuild, old['build_id'])
                if build is None:
                    raise ValueError('ISOLATED_BASELINE_BUILD_REQUIRED')
                report_id = build.manifest['facts'][0]['fact']['evidence'][0]['report_id'] if build.manifest['facts'] else None
                from app.models.full_report_evidence import ReportRevision
                revision = await db.get(ReportRevision, build.revision_id)
                report_id = revision.report_id
            plan = plans[old['sample_id']]
            prepared = await prepare_report_evidence(report_id, plan['ts_code'],template=plan['template'],as_of=datetime.now(timezone.utc))
            if prepared['build_id'] != old['build_id'] or prepared['physical_pages'] != old['physical_pages']:
                raise ValueError('CORPUS_BUILD_OR_PAGE_COUNT_CHANGED')
            results.append({'sample_id':old['sample_id'],'sha256':old['sha256'],'build_id':old['build_id'],
                            'pages':prepared['physical_pages'],'original_and_all_page_hashes_checked':True,
                            'key_field_coverage':build.manifest['key_field_coverage'],
                            'quality_status':'pending','g1_accepted':False,'full_analysis_complete':False})
        with args.output.open('x') as target:
            json.dump({'processor_sha256':PROCESSOR_AT_IMPORT,'samples':results,'reports':len(results),
                       'pages':sum(r['pages'] for r in results),'financial_reviews':0},target,ensure_ascii=False,indent=2)
        print(json.dumps({'reports':len(results),'pages':sum(r['pages'] for r in results),'financial_reviews':0}))
    finally:
        await async_engine.dispose()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    url=make_url(os.environ.get('FULL_REPORT_TEST_DATABASE_URL',''));socket=url.query.get('host')
    if (url.drivername!='postgresql+asyncpg' or url.host is not None or url.password is not None
            or not isinstance(socket,str) or not Path(socket).is_dir() or Path(socket).stat().st_mode & 0o077
            or not Path(socket).parent.name.startswith('panxiao-full-analysis.')):
        raise SystemExit('Private acceptance PostgreSQL socket required.')
    os.environ['DATABASE_URL']=os.environ['FULL_REPORT_TEST_DATABASE_URL']
    asyncio.run(recheck(args))
