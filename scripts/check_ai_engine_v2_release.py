"""Require actual 120-case observations and matching local trace digests.

This validates artifacts, not their truthfulness; independent review and signed
CI provenance remain necessary. It never executes model/judge/provider calls.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path


def check(observations: Path, artifacts: Path, candidate: str) -> list[str]:
    root=Path(__file__).resolve().parents[1]
    spec=importlib.util.spec_from_file_location('v2_reference_gate',root/'docs/ai-engine-v2/reference/eval_gate.py')
    if spec is None or spec.loader is None:
        raise ValueError('REFERENCE_GATE_MISSING')
    gate=importlib.util.module_from_spec(spec);spec.loader.exec_module(gate)
    cases=json.loads((root/'docs/ai-engine-v2/eval/cases.json').read_text())
    rows=json.loads(observations.read_text())
    if not isinstance(rows,list) or not all(isinstance(row,dict) for row in rows):
        raise ValueError('OBSERVATIONS_LIST_REQUIRED')
    errors=gate.evaluate(cases,rows)
    base=artifacts.resolve()
    for row in rows:
        if row.get('validation_scope') == 'isolated_fixture_application':
            errors.append('ISOLATED_FIXTURE_NOT_PRODUCTION_RELEASE_EVIDENCE')
        if row.get('candidate_digest') != candidate:
            errors.append('CANDIDATE_MISMATCH')
        relative=Path(row.get('trace_artifact',''))
        path=base/relative
        if relative.is_absolute() or '..' in relative.parts or path.is_symlink() or not path.resolve().is_relative_to(base) or not path.is_file():
            errors.append('TRACE_NOT_OWNED_ARTIFACT')
        elif hashlib.sha256(path.read_bytes()).hexdigest()!=row.get('trace_sha256'):
            errors.append('TRACE_DIGEST_MISMATCH')
    return errors


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--observations',type=Path,required=True)
    parser.add_argument('--artifacts',type=Path,required=True)
    parser.add_argument('--candidate',required=True)
    args=parser.parse_args()
    try:errors=check(args.observations,args.artifacts,args.candidate)
    except (ValueError,OSError,KeyError,TypeError):errors=['REQUIRED_APPLICATION_EVIDENCE_MISSING_OR_INVALID']
    print(json.dumps({'passed':not errors,'errors':errors},ensure_ascii=False))
    raise SystemExit(1 if errors else 0)
