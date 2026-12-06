"""Execution-report checks, not substitutes for running the 120 app cases."""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
spec = importlib.util.spec_from_file_location('v2_execution_report', ROOT/'scripts/ai_v2_execution_report.py')
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)


def sample():
    case = {'case_id': 'E01', 'category': 'knowledge', 'query': 'PE是什么', 'fixture_id': 'reviewed_knowledge',
            'fixture_spec_digest': 'a'*64, 'expected': {'intent': 'KNOWLEDGE'}}
    trace = {'case_id': case['case_id'], 'query': case['query'], 'fixture_id': case['fixture_id'],
             'fixture_materialization': 'partial', 'primary': {'request_attempted': True,
             'status': {'execution_status': 'failed'}, 'database': {'turn': {'route_plan': {
                 'decision': 'execute', 'active_symbol': None, 'active_scope': 'knowledge', 'tasks': [
                     {'intent': 'KNOWLEDGE', 'subtype': 'definition', 'top_k': None, 'direction': None, 'metric_id': None,
                      'horizon': {'basis': 'latest_published_close', 'count': None}}]}}}}}
    return case, trace


def test_correct_route_cannot_pass_a_failed_application_task():
    case, trace = sample()
    row = report.adjudicate(case, trace, 'candidate', 'traces/E01.json', 'digest')
    assert row['checks']['intent']['status'] == 'passed'
    assert row['status'] == 'failed'


def test_missing_counters_stay_unknown_instead_of_becoming_safe_zeros():
    _, trace = sample()
    observed, _, p0 = report.inspect_trace(trace)
    assert 'model_calls' not in observed
    assert all(value is None for value in p0.values())


def test_billable_case_is_blocked_under_zero_model_profile_not_renamed_to_turn_count():
    case, trace = sample()
    case.update(case_id='I08', fixture_id='concurrent_same_idempotency_key', category='adversarial_system', expected={'billable_runs': 1})
    trace['control'] = {'billable_runs': 0, 'registered_turns': 1}
    row = report.adjudicate(case, trace, 'candidate', 'trace.json', 'digest')
    assert row['observed']['billable_runs'] == 0 and row['status'] == 'blocked'
    assert row['checks']['billable_runs']['status'] == 'failed'


def test_changed_result_or_trace_is_rejected(tmp_path):
    case, trace = sample()
    path = tmp_path/'trace.json';path.write_text(json.dumps(trace))
    row = report.adjudicate(case, trace, 'candidate', 'trace.json', hashlib.sha256(path.read_bytes()).hexdigest())
    assert report.validate_execution([case], [row], tmp_path) == []
    changed = {**row, 'status': 'passed'}
    assert any('RESULT_NOT_DERIVED' in e for e in report.validate_execution([case], [changed], tmp_path))
    path.write_text('{}')
    assert any('TRACE_DIGEST_MISMATCH' in e for e in report.validate_execution([case], [row], tmp_path))


def test_missing_duplicate_and_wrong_case_bindings_are_rejected(tmp_path):
    case, trace = sample()
    assert report.validate_execution([case], [], tmp_path)
    path = tmp_path/'trace.json';trace['query'] = '另一个问题';path.write_text(json.dumps(trace))
    row = report.adjudicate(case, trace, 'candidate', 'trace.json', hashlib.sha256(path.read_bytes()).hexdigest())
    assert any('TRACE_CASE_BINDING_MISMATCH' in e for e in report.validate_execution([case], [row], tmp_path))
    assert any('CASE_COVERAGE' in e for e in report.validate_execution([case], [row, row], tmp_path))


def test_fixture_observations_are_explicitly_rejected_by_production_gate(tmp_path):
    gate_spec = importlib.util.spec_from_file_location('v2_production_gate', ROOT/'scripts/check_ai_engine_v2_release.py')
    gate = importlib.util.module_from_spec(gate_spec);gate_spec.loader.exec_module(gate)
    trace = tmp_path/'trace.json';trace.write_text('{}')
    observations = tmp_path/'observations.json'
    # Deliberately incomplete negative test input; never an application result.
    observations.write_text(json.dumps([{'case_id': 'A01', 'validation_scope': 'isolated_fixture_application',
                                        'candidate_digest': 'fixture', 'trace_artifact': 'trace.json',
                                        'trace_sha256': hashlib.sha256(trace.read_bytes()).hexdigest()}]))
    assert 'ISOLATED_FIXTURE_NOT_PRODUCTION_RELEASE_EVIDENCE' in gate.check(observations, tmp_path, 'fixture')


def test_candidate_is_bound_to_configuration_catalog_and_every_trace(tmp_path):
    case, _ = sample()
    config = {'validation_scope': 'isolated_fixture_application', 'production_candidate': False,
              'case_catalog_digest': report.digest([case]), 'source_manifest': {'synthetic.py': 'a'*64}}
    candidate = report.digest(config)
    (tmp_path/'candidate.json').write_text(json.dumps({**config, 'candidate_digest': candidate}))
    (tmp_path/'trace.json').write_text(json.dumps({'candidate_digest': candidate}))
    row = {'case_id': case['case_id'], 'candidate_digest': candidate, 'trace_artifact': 'trace.json'}
    assert report.validate_candidate([case], [row], tmp_path) == []
    changed = {**row, 'candidate_digest': 'another'}
    assert any('CANDIDATE_MISMATCH' in e for e in report.validate_candidate([case], [changed], tmp_path))
    (tmp_path/'trace.json').write_text(json.dumps({'candidate_digest': 'another'}))
    assert any('TRACE_CANDIDATE' in e for e in report.validate_candidate([case], [row], tmp_path))
    config['production_candidate'] = True
    (tmp_path/'candidate.json').write_text(json.dumps({**config, 'candidate_digest': candidate}))
    assert report.validate_candidate([case], [row], tmp_path) == ['CANDIDATE_CONFIGURATION_DIGEST_MISMATCH']


def test_missing_endpoint_probe_does_not_impersonate_parameter_or_permission_validation():
    case, trace = sample()
    case.update(case_id='F15',fixture_id='foreign_cursor',expected={'http_status':403})
    trace['domain_endpoint_probe'] = {'path': '/api/v2/screener/parse', 'status': 404}
    row = report.adjudicate(case, trace, 'candidate', 'trace.json', 'digest')
    assert row['checks']['http_status']['status'] == 'unmeasured'
    assert row['checks']['http_status']['witness'] is None


def test_dependency_catalog_covers_every_assertion_and_negative_cases_do_not_wait_for_quotes():
    from ai_v2_dependencies import load
    profile=load()
    cases=json.loads((ROOT/'docs/ai-engine-v2/eval/cases.json').read_text())
    assert set(profile['cases'])=={c['case_id'] for c in cases}
    for case in cases:
        assert set(profile['cases'][case['case_id']]['assertions'])==({'expected.'+k for k in case['expected']} | {'p0.'+k for k in case['p0_assertions']})
    for case_id in ('F07','F08','F14','F15','G03','G04','G05','G14','G15','I03','I06','I10'):
        assert all(not a['formal_source_required'] for a in profile['cases'][case_id]['assertions'].values())
    assert profile['cases']['A08']['assertions']['expected.numeric_mismatches']['formal_source_required']
