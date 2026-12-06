"""Strict versioned per-case/per-assertion dependency lookup; no categories."""
from functools import lru_cache
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT/'docs/implementation/ai-engine-v2/assertion-dependencies.v1.json'


@lru_cache(maxsize=1)
def load() -> dict:
    raw = PATH.read_bytes()
    value = json.loads(raw)
    catalog_path = ROOT/'docs/ai-engine-v2/eval/cases.json'
    cases = json.loads(catalog_path.read_text())
    if (value['schema_version'] != 'application_assertion_dependencies.v1'
            or value['case_catalog_sha256'] != hashlib.sha256(catalog_path.read_bytes()).hexdigest()
            or set(value['cases']) != {c['case_id'] for c in cases}):
        raise ValueError('ASSERTION_DEPENDENCY_CATALOG_MISMATCH')
    for case in cases:
        record = value['cases'][case['case_id']]
        expected = {'expected.'+k for k in case['expected']} | {'p0.'+k for k in case['p0_assertions']}
        if record['fixture_id'] != case['fixture_id'] or set(record['assertions']) != expected:
            raise ValueError('ASSERTION_DEPENDENCY_COVERAGE_MISMATCH')
        for requirement in record['assertions'].values():
            if (type(requirement['formal_source_required']) is not bool or not requirement['reason']
                    or not requirement['materials'] or requirement['acceptance_layer'] not in {'workflow_fixture','real_source_observation'}):
                raise ValueError('ASSERTION_DEPENDENCY_INVALID')
    return {**value, 'sha256': hashlib.sha256(raw).hexdigest()}


def for_case(case: dict) -> dict:
    profile = load()
    record = profile['cases'][case['case_id']]
    if (record['fixture_id'] != case['fixture_id']
            or not {'expected.'+k for k in case['expected']} <= set(record['assertions'])):
        raise ValueError('CASE_DEPENDENCY_BINDING_INVALID')
    return {'version': profile['schema_version'], 'sha256': profile['sha256'], **record}
