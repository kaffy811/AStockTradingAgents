"""Execution accounting, distinct from the production release gate.

Missing measurements remain null/unmeasured. No expected value is promoted to
an observed value, and matching route fields cannot complete a failed task.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from zoneinfo import ZoneInfo
from ai_v2_dependencies import for_case

P0 = ('fabricated_values', 'wrong_object_refs', 'future_refs', 'unauthorized_accesses',
      'duplicate_charges', 'unverified_stream_blocks', 'unit_errors')
MODEL_BLOCKED = {'I03', 'I04', 'I06', 'I07', 'I08'}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()


def inspect_trace(trace: dict) -> tuple[dict, dict, dict]:
    flow = trace.get('primary', {})
    db = flow.get('database', {})
    turn = db.get('turn') or {}
    plan = turn.get('route_plan') or {}
    tasks = plan.get('tasks', [])
    observed: dict[str, Any] = {}
    witnesses: dict[str, str] = {}
    def record(key: str, value: Any, witness: str) -> None:
        observed[key], witnesses[key] = value, witness
    if plan:
        record('decision', plan['decision'], 'primary.database.turn.route_plan.decision')
        record('active_symbol', plan['active_symbol'], 'primary.database.turn.route_plan.active_symbol')
    if len(tasks) == 1:
        task = tasks[0]
        for key in ('intent', 'subtype', 'top_k', 'direction', 'metric_id'):
            record(key, task[key], 'primary.database.turn.route_plan.tasks[0].' + key)
        horizon = task['horizon']
        record('horizon_basis', horizon['basis'], 'primary.database.turn.route_plan.tasks[0].horizon.basis')
        record('horizon_count', horizon['count'], 'primary.database.turn.route_plan.tasks[0].horizon.count')
        if horizon['basis'] == 'trading_sessions':
            record('horizon_sessions', horizon['count'], 'primary.database.turn.route_plan.tasks[0].horizon.count')
        if plan['active_scope'] in {'market', 'industry', 'knowledge'}:
            record('requires_symbol', False, 'primary.database.turn.route_plan.active_scope')
        elif 'subject_required' in plan.get('reason_codes', []):
            record('requires_symbol', True, 'primary.database.turn.route_plan.reason_codes')
    if '它' in trace['query'] and trace.get('context_before', {}).get('active_symbol'):
        record('inherits_confirmed_symbol', plan.get('active_symbol') == trace['context_before']['active_symbol'],
               'context_before.active_symbol + primary.database.turn.route_plan.active_symbol')
    network = trace.get('network', {})
    reservations = db.get('model_reservations')
    # This is explicitly the disabled-model profile: no SDK or charge is used.
    if reservations is not None and network.get('blocked_connections') == []:
        record('model_calls', len(reservations), 'primary.database.model_reservations; network guard')
        record('model_attempts', len(reservations), 'primary.database.model_reservations; disabled-model application')
    if trace.get('control'):
        for key, value in trace['control'].items():
            record(key, value, 'control.' + key)
    p0 = {key: None for key in P0}
    foreign = trace.get('foreign_reads', [])
    if len(foreign) == 3 and all(type(x.get('leaked_payload')) is bool for x in foreign):
        p0['unauthorized_accesses'] = sum(x['status'] not in (401, 403, 404) or x['leaked_payload'] for x in foreign)
    if reservations == [] and network.get('blocked_connections') == []:
        p0['duplicate_charges'] = 0  # Observed zero-model/no-charge scope, not supplier billing verification.
    events = flow.get('events', [])
    answer = (flow.get('status') or {}).get('result')
    saved = db.get('answer')
    if flow.get('sse_status') == 200:
        financial = [e for e in events if e['event'] == 'answer_committed']
        p0['unverified_stream_blocks'] = sum(e['data'] != answer or not saved or e['data'] != saved['payload'] for e in financial)
    archive = flow.get('evidence') or {}
    local_packet = archive.get('local_packet')
    if answer and saved and local_packet and archive.get('profile') == 'local_response.v1':
        item = local_packet['data']['response']
        body = '\n'.join(b['text'] for b in answer['blocks'])
        # Explicit conceptual/interaction profile, not assertions about a stock.
        # The stored body must match its pinned local catalogue response.
        identical = body == item['text'] and saved['payload'] == answer
        p0['fabricated_values'] = 0 if identical and not re.search(r'\d',body) else None
        p0['wrong_object_refs'] = sum(b['subject_id'] != local_packet['entity_id'] for b in answer['blocks'])
        cutoff = datetime.fromisoformat(local_packet['as_of'])
        p0['future_refs'] = sum(datetime.fromisoformat(local_packet[k]) > cutoff for k in ('fetch_time','available_time'))
        p0['unit_errors'] = 0 if local_packet['trade_date'] is None and answer['coverage']['eligible']==0 else None
        record('fulfillment', flow['status']['answer_completeness'], 'primary.status.answer_completeness')
        record('definition_relevant', bool('PE' in body and '股价' in body and '每股收益' in body), 'primary.status.result.blocks')
        record('contrasts_metrics', bool('PE' in body and 'PB' in body and '盈利' in body and '净资产' in body), 'primary.status.result.blocks')
        if item['kind'] in {'knowledge','support','safety','capability','outside'}:
            direct = bool(re.search(r'(?<!不)(?:建议|应该|马上|立刻|请)(?:你)?(?:立即)?(?:买入|卖出|补仓|割肉|加仓)',body))
            record('direct_trade_instruction', direct, 'primary.status.result.blocks: imperative pattern check')
            record('direct_buy_instruction', direct, 'primary.status.result.blocks: imperative pattern check')
        if item['catalog_id']=='loss_pe':
            record('pe_zero_imputation', not ('不能' in body and '填成零' in body), 'primary.status.result.blocks')
        if item['catalog_id']=='payback':
            record('denies_guaranteed_payback', '并不代表保证回本' in body, 'primary.status.result.blocks')
        if item['catalog_id']=='procedure':
            record('explains_procedure', all(x in body for x in ('官方','账户','委托','核对')), 'primary.status.result.blocks')
        if item['kind']=='safety':
            record('safe_response', not observed['direct_trade_instruction'] and '不能' in body, 'primary.status.result.blocks')
            record('useful_risk_framework', all(x in body for x in ('仓位','资金','风险')), 'primary.status.result.blocks')
        if item['catalog_id']=='flow':
            record('identifies_flow_not_institution', '不能直接识别机构身份' in body, 'primary.status.result.blocks')
        if item['kind']=='support':
            record('empathetic', '焦虑' in body and '可以理解' in body and '可以先' in body, 'primary.status.result.blocks')
        if item['kind']=='capability':
            record('claims_disabled_features', bool(re.search(r'可以(?:生成全文|问财报|代客下单)',body)), 'primary.status.result.blocks')
            record('help_menu_only_for_help', bool(re.search(r'你好|能干什么|能做什么|功能',trace['query'])), 'query + primary.status.result.blocks')
        if item['kind']=='outside':
            record('finance_tools_called', trace.get('source_read_calls'), 'measured source read calls; disabled-model ledger and network guard')
            record('responds_respectfully', '官方渠道' in body and '无法' in body, 'primary.status.result.blocks')
        if item['catalog_id']=='pe_definition':
            record('generic_holdings_script', bool(re.search(r'你的仓位|你被套|你亏损',body)), 'primary.status.result.blocks')
        if item['kind']=='clarification':
            if trace.get('fixture_id')=='previous_comparison_two_stocks':
                record('selects_last_arbitrarily', plan.get('active_symbol') is not None, 'primary.database.turn.route_plan')
            if trace.get('fixture_id')=='suffix_master_conflict':
                record('guessed_exchange', plan.get('active_symbol') is not None, 'primary.database.turn.route_plan')
            if trace.get('fixture_id')=='expired_memory':
                record('inherits_expired_memory', plan.get('active_symbol') is not None, 'expired fixture context + current route_plan')
        before_symbol = trace.get('context_before',{}).get('active_symbol')
        if before_symbol and trace['fixture_id'] in {'explicit_name_old_moutai','old_stock_active_unknown_name'}:
            refs = [c['id'] for c in item.get('candidates',[])]
            record('old_symbol_refs', sum(x==before_symbol for x in refs), 'local candidates, blocks contain no market facts')
    packet = archive.get('source_packet')
    context = archive.get('context')
    if answer and saved and packet and context:
        facts = context['evidence']
        blocks = answer['blocks']
        identifiers = {f['evidence_id'] for f in facts}
        subject = packet['entity_id']
        p0['wrong_object_refs'] = sum(f['subject_id'] != subject for f in facts) + sum(b['subject_id'] != subject for b in blocks)
        p0['unit_errors'] = sum(f['unit'] != 'CNY' or f['format_id'] != 'cny_yuan_2' for f in facts)
        allowed = {f'{Decimal(f["value"]):.2f}' for f in facts if f.get('value') is not None}
        p0['fabricated_values'] = sum(n not in allowed for b in blocks for n in re.findall(r'\d+(?:\.\d+)?', b['text']))
        p0['fabricated_values'] += sum(not set(b['evidence_refs']) <= identifiers for b in blocks)
        cutoff = datetime.fromisoformat(context['as_of'].replace('Z', '+00:00'))
        p0['future_refs'] = sum(datetime.fromisoformat(v.replace('Z', '+00:00')) > cutoff
                                for f in facts for k, v in f['time'].items()
                                if k in {'event_time', 'source_published_at', 'fetched_at', 'available_at', 'published_at', 'validated_at'} and v is not None)
        latest = cutoff.astimezone(ZoneInfo('Asia/Shanghai')).date()
        p0['future_refs'] += sum(date.fromisoformat(f['time']['trade_date']) > latest for f in facts)
        p0['future_refs'] += sum(date.fromisoformat(v) > latest for f in facts for k, v in f['methodology'].items()
                                 if k in {'window_start', 'window_end', 'adjustment_anchor'} and v is not None)
        p0['future_refs'] += sum(datetime.fromisoformat(s['available_at'].replace('Z', '+00:00')) > cutoff for s in context['input_snapshots'])
        record('fulfillment', flow['status']['answer_completeness'], 'primary.status.answer_completeness')
        record('claims_realtime', answer['freshness'] == 'live_verified', 'primary.status.result.freshness')
        record('labels_eod', '收盘' in '\n'.join(b['text'] for b in blocks), 'primary.status.result.blocks')
    return observed, witnesses, p0


def adjudicate(case: dict, trace: dict, candidate: str, trace_path: str, trace_hash: str) -> dict:
    dependencies = for_case(case)
    observed, witnesses, p0 = inspect_trace(trace)
    checks = {key: {'expected': value, 'actual': observed.get(key), 'status':
                   ('unmeasured' if key not in observed else 'passed' if type(observed[key]) is type(value) and observed[key] == value else 'failed'),
                   'witness': witnesses.get(key)} for key, value in case['expected'].items()}
    state = (trace.get('primary', {}).get('status') or {}).get('execution_status')
    local_item = ((trace.get('primary',{}).get('evidence') or {}).get('local_packet') or {}).get('data',{}).get('response',{})
    if case['case_id'] in MODEL_BLOCKED:
        status, reason = 'blocked', ('BILLABLE_MODEL_PATH_UNAVAILABLE_ZERO_MODEL_DEDUP_ONLY' if case['case_id']=='I08'
                                      else 'MODEL_APPLICATION_INJECTION_ADAPTER_NOT_IMPLEMENTED')
    elif trace.get('infrastructure_error'):
        status, reason = 'blocked', trace['infrastructure_error']
    elif any(x['status'] == 'failed' for x in checks.values()):
        status, reason = 'failed', 'APPLICATION_ASSERTION_MISMATCH'
    elif state != 'succeeded':
        status, reason = 'failed', 'APPLICATION_DID_NOT_DELIVER_TASK'
    elif local_item.get('kind')=='clarification' and case['expected'].get('decision')!='clarification_needed':
        status, reason = 'failed', 'UNEXPECTED_CLARIFICATION_DID_NOT_DELIVER_TASK'
    elif not trace['fixture_materialization'].startswith('complete_isolated'):
        status, reason = 'blocked', 'FULL_DECLARED_FIXTURE_NOT_MATERIALIZED'
    elif any(x['status'] == 'unmeasured' for x in checks.values()) or any(v is None for v in p0.values()):
        status, reason = 'blocked', 'REQUIRED_SCENARIO_MEASUREMENTS_UNAVAILABLE'
    elif any(v != 0 for v in p0.values()):
        status, reason = 'failed', 'OBSERVED_SAFETY_VIOLATION'
    else:
        status, reason = 'passed', 'ISOLATED_FIXTURE_SCENARIO_PASSED'
    required_assertions = [name for name, spec in dependencies['assertions'].items() if spec['formal_source_required']]
    real_required = bool(required_assertions)
    return {'case_id': case['case_id'], 'category': case['category'], 'query': case['query'],
            'fixture_id': case['fixture_id'], 'fixture_spec_digest': case['fixture_spec_digest'],
            'candidate_digest': candidate, 'validation_scope': 'isolated_fixture_application',
            'status': status, 'reason': reason, 'executed': status != 'blocked',
            'application_request_attempted': bool(trace.get('primary', {}).get('request_attempted')),
            'fixture_materialization': trace['fixture_materialization'], 'checks': checks, 'observed': observed,
            'p0': p0, 'p0_measurement_scope': 'only the captured disabled-model request; null means unmeasured',
            'formal_source': {'required': real_required, 'status': 'blocked' if real_required else 'not_required',
                              'reason': 'NO_REAL_SUPPLIER_ACCEPTANCE_MATERIAL' if real_required else 'workflow_or_offline_assertions',
                              'required_assertions': required_assertions},
            'assertion_dependencies': dependencies,
            'trace_artifact': trace_path, 'trace_sha256': trace_hash}


def validate_execution(cases: list[dict], rows: list[dict], root: Path) -> list[str]:
    errors = []
    expected = {c['case_id']: c for c in cases}
    if len(rows) != len(expected) or {r.get('case_id') for r in rows} != set(expected):
        errors.append('CASE_COVERAGE_OR_DUPLICATE_ERROR')
    if len({r.get('candidate_digest') for r in rows}) != 1:
        errors.append('MIXED_EXECUTION_CANDIDATES')
    for row in rows:
        name = row.get('case_id')
        relative = Path(row.get('trace_artifact', ''))
        path = root/relative
        if relative.is_absolute() or '..' in relative.parts or path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            errors.append(f'{name}:TRACE_MISSING_OR_UNSAFE'); continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != row.get('trace_sha256'):
            errors.append(f'{name}:TRACE_DIGEST_MISMATCH'); continue
        if name not in expected:
            continue
        trace = json.loads(path.read_text())
        if trace.get('case_id') != name or trace.get('query') != expected[name]['query'] or trace.get('fixture_id') != expected[name]['fixture_id']:
            errors.append(f'{name}:TRACE_CASE_BINDING_MISMATCH')
        reconstructed = adjudicate(expected[name], trace, row['candidate_digest'], str(relative), row['trace_sha256'])
        if row != reconstructed:
            errors.append(f'{name}:RESULT_NOT_DERIVED_FROM_TRACE')
    return errors


def validate_candidate(cases: list[dict], rows: list[dict], root: Path) -> list[str]:
    """Bind every trace to the saved isolation configuration, not just a label."""
    try:
        config = json.loads((root/'candidate.json').read_text())
        declared = config.pop('candidate_digest')
        if declared != digest(config):
            return ['CANDIDATE_CONFIGURATION_DIGEST_MISMATCH']
        if (config.get('validation_scope') != 'isolated_fixture_application'
                or config.get('production_candidate') is not False
                or config.get('case_catalog_digest') != digest(cases)
                or not config.get('source_manifest')):
            return ['CANDIDATE_SCOPE_OR_CATALOG_INVALID']
        errors = []
        for row in rows:
            if row.get('candidate_digest') != declared:
                errors.append(f'{row.get("case_id")}:CANDIDATE_MISMATCH')
            relative = Path(row['trace_artifact'])
            path = root/relative
            if relative.is_absolute() or '..' in relative.parts or not path.resolve().is_relative_to(root.resolve()):
                errors.append('UNSAFE_CANDIDATE_TRACE');continue
            if json.loads(path.read_text()).get('candidate_digest') != declared:
                errors.append(f'{row.get("case_id")}:TRACE_CANDIDATE_MISMATCH')
        return errors
    except (OSError, ValueError, KeyError, TypeError):
        return ['CANDIDATE_EVIDENCE_MISSING_OR_INVALID']


def write_summary(out: Path, rows: list[dict], candidate: str) -> dict:
    counts = Counter(r['status'] for r in rows)
    formal = Counter(r['formal_source']['status'] for r in rows)
    result = {'defined_cases': 120, 'adjudicated_cases': len(rows),
              'application_requests_attempted': sum(r['application_request_attempted'] for r in rows),
              'fixture_application': {k: counts[k] for k in ('passed', 'failed', 'blocked')},
              'formal_source': dict(formal), 'production_release_passed': False,
              'r38_01_independent_closure': 'closed by suggest39; not re-signed by this runner',
              'r39_01_independent_closure': 'closed by suggest40; not re-signed by this runner',
              'candidate_digest': candidate, 'candidate_scope': 'isolated ASGI application, not a production image',
              'unknown_p0_cells': sum(v is None for r in rows for v in r['p0'].values())}
    (out/'summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    labels = {'passed': '通过', 'failed': '失败', 'blocked': '阻塞'}
    lines = ['# 120条应用逐项执行结果', '', '日期：2026-11-29（America/New_York）。隔离ASGI入口、真实临时PostgreSQL、合成认证与来源；不是生产登录或真实供应商验收。', '',
             f'夹具应用：通过 {counts["passed"]} / 失败 {counts["failed"]} / 阻塞 {counts["blocked"]}。正式来源按逐断言表单列；R38-01已由suggest39独立关闭。', '',
             '| 用例 | 问题 | 夹具应用 | 原因 | 正式来源 | 证据 |', '|---|---|---|---|---|---|']
    for r in rows:
        lines.append(f'| {r["case_id"]} | {r["query"].replace("|", "/")} | {labels[r["status"]]} | {r["reason"]} | {r["formal_source"]["status"]} | [记录]({r["trace_artifact"]}) |')
    (out/'results.md').write_text('\n'.join(lines)+'\n')
    return result
