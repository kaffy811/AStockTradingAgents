"""Replay *all* row observations from an already verified, frozen R2 package.

This supplement does not query a database, dispatch a model or qualify facts.
Rejections from otherwise-covered fields are retained as well as G1 gap rows.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import logging
from pathlib import Path

from scripts.export_full_report_r2_evidence import EvidenceFiles
from scripts.verify_full_report_r2_export import verify

log=logging.getLogger(__name__)


def export(base: Path, output: Path) -> dict:
    from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, processor_fingerprint
    from app.services.full_report.preparation import _financial_inventory
    from app.services.full_report.parser import digest
    from app.services.verified_report_revision import VerifiedReportRevision

    checked=verify(base)
    if checked['processor_sha256'] != PROCESSOR_AT_IMPORT:
        raise ValueError('SAME_FROZEN_PROCESSOR_REQUIRED')
    files=EvidenceFiles(output)
    summaries=[]
    for sample in json.loads((base/'samples.json').read_text()):
        prefix=base/'reports'/sample['sample_id']
        binding=json.loads((prefix/'binding-and-status.json').read_text())
        pages=[json.loads(gzip.decompress((prefix/'pages'/f'{number}.json.gz').read_bytes()))
               for number in range(1,sample['pages']+1)]
        identity=binding['identity']
        revision=VerifiedReportRevision(identity['report_id'],identity['ts_code'],sample['pdf_sha256'],identity['pdf_url'],
            tuple((p['physical_page'],p['text']) for p in pages if p['quality_status']=='native_text'))
        observations=[]
        records,conflicts,origins=_financial_inventory(identity,revision,datetime.now(timezone.utc),observations=observations,pages=pages)
        events=[{'event_id':digest([PROCESSOR_AT_IMPORT,sample['pdf_sha256'],i,row]),
                 'observation_only_not_admission':True,**row} for i,row in enumerate(observations)]
        files.json(sample['sample_id']+'.json.gz',{'sample_id':sample['sample_id'],'build_id':sample['build_id'],
            'pdf_sha256':sample['pdf_sha256'],'binding':binding['binding'],'observations':events,
            'fresh_extracted_fact_ids':[r['fact']['fact_id'] for r in records], 'conflicts':conflicts,
            'professional_approval':False},compressed=True)
        summaries.append({'sample_id':sample['sample_id'],'row_observations':len(events),
            'rejected_or_unconfirmed_observations':sum(e['reason_code']!='VERIFIED_CELLS_REQUIRE_CURRENT_PERIOD_CHECK' for e in events)})
        log.info('Row observations exported reports=%s sample=%s',len(summaries),sample['sample_id'])
    if processor_fingerprint()!=PROCESSOR_AT_IMPORT:
        raise ValueError('PROCESSOR_CHANGED_DURING_EXPORT')
    result={'state':'complete','processor_sha256':PROCESSOR_AT_IMPORT,
        'base_manifest_sha256':hashlib.sha256((base/'manifest.json').read_bytes()).hexdigest(),
        'reports':summaries,'files':list(files.files),'database_queries':0,'model_calls':0,'approvals_created':0,
        'notice':'Observation events overlap by decoder and stage; counts are not unique economic facts or defects.'}
    files.json('manifest.json',result)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        result=export(args.base,args.output)
        print(json.dumps({'reports':len(result['reports']),'processor_sha256':result['processor_sha256']},indent=2))
    except (ValueError,OSError,KeyError) as exc:
        log.error('Observation export failed type=%s; partial directory is not accepted',type(exc).__name__)
        raise SystemExit(1) from None
