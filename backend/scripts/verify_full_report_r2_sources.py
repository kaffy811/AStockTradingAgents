"""Reproduce frozen source denominators, fact admission and formulas offline.

Requires the same repository processor. No database query, model, approval or
execution of exported source is performed. Byte verification comes first.
"""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from scripts.verify_full_report_r2_export import verify


def load_gzip(path: Path, limit: int) -> dict:
    with gzip.open(path,'rb') as source:
        content=source.read(limit+1)
    if len(content)>limit:
        raise ValueError('SOURCE_RECHECK_RESOURCE_LIMIT')
    return json.loads(content)


def verify_sources(root: Path) -> dict:
    from app.services.full_report.analysis_evidence import make_bundle, PROCESSOR_AT_IMPORT, processor_fingerprint
    from app.services.full_report.source_coverage import verify_source_coverage
    from app.services.full_report.parser import digest

    checked=verify(root)
    if checked['processor_sha256']!=PROCESSOR_AT_IMPORT:
        raise ValueError('SAME_FROZEN_PROCESSOR_REQUIRED')
    reports=[]
    for sample in json.loads((root/'samples.json').read_text()):
        prefix=root/'reports'/sample['sample_id']
        binding=json.loads((prefix/'binding-and-status.json').read_text())
        pages=[load_gzip(prefix/'pages'/f'{i}.json.gz',4*1024*1024) for i in range(1,sample['pages']+1)]
        manifest=load_gzip(prefix/'manifest.json.gz',80*1024*1024)
        saved=load_gzip(prefix/'model-input.json.gz',80*1024*1024)
        if not verify_source_coverage(saved,pages):
            raise ValueError('ARCHIVED_SOURCE_DENOMINATOR_MISMATCH')
        replay=make_bundle(manifest,pages,binding['identity'],binding['binding'],binding['sections'])
        if digest(replay)!=digest(saved):
            raise ValueError('SOURCE_FACT_OR_FORMULA_REPLAY_MISMATCH')
        reports.append({'sample_id':sample['sample_id'],'pages':len(pages),'source_denominator_verified':True,
                        'fact_and_formula_input_reproduced':True,'admitted_fact_ids':sorted(replay['facts']),
                        'calculation_ids':[c['calculation_id'] for c in replay['calculations']]})
    if processor_fingerprint()!=PROCESSOR_AT_IMPORT:
        raise ValueError('PROCESSOR_CHANGED_DURING_REPLAY')
    return {'processor_sha256':PROCESSOR_AT_IMPORT,'reports':reports,'model_calls':0,'database_queries':0,
            'professional_approval':False,'scope':'extracted-source conservation and machine replay; not visual or financial signoff'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:
        result=verify_sources(args.root)
        with args.output.open('x') as handle:json.dump(result,handle,ensure_ascii=False,indent=2)
        print(json.dumps({'reports':len(result['reports']),'pages':sum(r['pages'] for r in result['reports']),
                          'processor_sha256':result['processor_sha256']},indent=2))
    except (ValueError,OSError,KeyError) as exc:
        raise SystemExit(type(exc).__name__+': source replay verification failed') from None
