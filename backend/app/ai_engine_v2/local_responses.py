"""Separate nonmarket delivery contract; never widens the quote/fact guard.

Rebuild the entire response from the persisted request, route, pinned master and
code catalogue on replay. No free model text, client facts, tools or market data.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any
from uuid import UUID, NAMESPACE_URL, uuid5

from .api import RuntimeFailure
from .claims import AnswerEnvelope, RoutePlan
from .contracts import StandardDataPacket
from .response_catalog import CATALOG_DIGEST, TEXTS, VERSION, assess_request
from .request_coverage import POLICY_DIGEST, REFUSAL_TEXT

PROFILE = 'local_response.v1'
ERROR = 'LOCAL_RESPONSE_BINDING_FAILURE'


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def supports(plan: RoutePlan) -> bool:
    return (plan.decision in {'clarification_needed', 'safe_response', 'out_of_scope'} and not plan.tasks) or (
        plan.decision == 'execute' and len(plan.tasks) == 1 and plan.tasks[0].intent == 'KNOWLEDGE'
        and plan.tasks[0].subtype in {'definition', 'support', 'rule'} and not plan.tasks[0].targets
        and set(plan.tasks[0].required_capabilities) == {'knowledge'})


def is_local(packet: StandardDataPacket[dict]) -> bool:
    return isinstance(packet.data, dict) and packet.data.get('profile') == PROFILE


def response(query: str, plan: RoutePlan, master: Any, as_of: datetime, quote_enabled: bool) -> dict:
    if not supports(plan):
        raise RuntimeFailure(503, ERROR)
    coverage = assess_request(query)
    selected = coverage.preset
    candidates = []
    coverage_refusal = 'request_coverage_unverified' in plan.reason_codes
    if coverage_refusal:
        if (not coverage.requires_clarification or plan.decision != 'clarification_needed'
                or plan.tasks or plan.candidates or plan.reason_codes != coverage.reason_codes):
            raise RuntimeFailure(503, ERROR)
        return {
            'kind': 'clarification', 'catalog_id': 'request_coverage',
            'catalog_version': VERSION, 'catalog_digest': CATALOG_DIGEST,
            'master_version': 'not_applicable', 'candidates': [], 'text': REFUSAL_TEXT,
            'fulfillment': 'needs_clarification', 'quote_enabled': False,
            'request_coverage': coverage.audit(),
        }
    if coverage.requires_clarification:
        # Even a stale or forged single-concept route may not publish answered.
        raise RuntimeFailure(503, ERROR)
    if plan.decision == 'clarification_needed':
        if selected:
            raise RuntimeFailure(503, ERROR)
        kind, code = 'clarification', 'identity_conflict' if 'qualified_identity_conflict' in plan.reason_codes else 'clarify'
        from .router import normalize
        ambiguous = [entity.entity_id for group in master.match(normalize(query), as_of) if len(group)>1 for entity in group][:8]
        if [t.id for t in plan.candidates] != ambiguous:
            raise RuntimeFailure(503, ERROR)
        for target in plan.candidates:
            entity = master.entities.get(target.id)
            if (not entity or entity.kind != target.kind or entity.name != target.label
                    or not entity.valid_from <= as_of < entity.valid_until):
                raise RuntimeFailure(503, ERROR)
            label = re.sub(r'[^\w\u4e00-\u9fff .()（）-]', '', entity.name)
            candidates.append({'id': entity.entity_id, 'kind': entity.kind, 'label': label})
        text = TEXTS[code]
        if candidates:
            text = '你指的是' + '、'.join(x['label'] for x in candidates) + '中的哪一个？请确认完整名称或代码，确认前不发布具体数据。'
        fulfillment = 'needs_clarification'
    else:
        if selected is None:
            raise RuntimeFailure(503, ERROR)
        kind, code = selected
        if (plan.decision == 'safe_response' and kind != 'safety'
                or plan.decision == 'out_of_scope' and kind != 'outside'
                or plan.decision == 'execute' and kind not in {'knowledge', 'support', 'capability'}):
            raise RuntimeFailure(503, ERROR)
        if kind == 'capability':
            text = TEXTS['capability']
            if quote_enabled:
                text += TEXTS['capability_quote']
            text += TEXTS['capability_limits']
        else:
            text = TEXTS[code]
        fulfillment = 'answered'
    return {'kind': kind, 'catalog_id': code, 'catalog_version': VERSION, 'catalog_digest': CATALOG_DIGEST,
            'master_version': master.version if kind=='clarification' else 'not_applicable', 'candidates': candidates, 'text': text,
            'fulfillment': fulfillment, 'quote_enabled': bool(quote_enabled and kind=='capability')}


def build(
    *, run: UUID, owner: UUID, request_hash: str, query: str, plan: RoutePlan,
    master: Any, as_of: datetime, answer_id: str, quote_enabled: bool,
) -> tuple[StandardDataPacket[dict], AnswerEnvelope, dict]:
    as_of = as_of.astimezone(timezone.utc)
    item = response(query, plan, master, as_of, quote_enabled)
    scope = hashlib.sha256(str(owner).encode()).hexdigest()
    binding = {'run_id': str(run), 'owner_scope_hash': scope, 'request_hash': request_hash,
               'query': query, 'plan': plan.model_dump(mode='json'), 'catalog_digest': CATALOG_DIGEST,
               'master_version': item['master_version'], 'quote_enabled': item['quote_enabled']}
    if 'request_coverage' in item:
        binding['coverage_policy_digest'] = POLICY_DIGEST
    snapshot = uuid5(NAMESPACE_URL, 'panxiao/local-response/' + digest(binding))
    context_id, entity_id = 'local_' + snapshot.hex, 'LOCAL/RESPONSE/' + run.hex
    ref = 'local_' + item['catalog_id']
    packet = StandardDataPacket[dict].model_validate_json(canonical({
        'snapshot_id': str(snapshot), 'entity_id': entity_id, 'trade_date': None, 'source_time': None,
        'fetch_time': as_of.isoformat(), 'available_time': as_of.isoformat(), 'as_of': as_of.isoformat(),
        'coverage_ratio': {'valid': 0, 'eligible': 0, 'scope_label': '本地概念或交互回应；非行情覆盖'},
        'degrade_reason': [], 'evidence_refs': [ref], 'source_revision': CATALOG_DIGEST,
        'trading_status': 'unknown', 'freshness': 'unknown', 'completeness': 'not_applicable',
        'execution_status': 'succeeded', 'answer_completeness': item['fulfillment'], 'model_status': 'disabled',
        'data': {'profile': PROFILE, 'binding': binding, 'response': item},
    }))
    blocks = [{'block_id': 'local_response', 'subject_id': entity_id, 'text': item['text'], 'evidence_refs': [ref]}]
    envelope = AnswerEnvelope.model_validate({
        'schema_version': 'assistant_delivery.v2', 'answer_id': answer_id, 'turn_request_id': str(run),
        'context_id': context_id, 'proposal_hash': digest(blocks), 'renderer_version': 'local_renderer_v1',
        'template_version': VERSION, 'blocks': blocks,
        'outcomes': [{'task_id': plan.tasks[0].task_id if plan.tasks else 'response_main',
                      'execution_state': 'succeeded', 'fulfillment_state': item['fulfillment'], 'reason_codes': list(plan.reason_codes)}],
        'coverage': {'eligible': 0, 'valid': 0, 'industry_target': 0, 'industry_valid': 0,
                     'classification_version': 'not_applicable', 'universe_version': item['master_version'],
                     'calculation_method': 'local_response_no_market_data'},
        'session_state': 'unknown', 'freshness': 'unknown', 'completeness': 'not_applicable',
        'model_state': 'disabled', 'action_ids': [],
    })
    archive = {'profile': PROFILE, 'snapshot_id': str(snapshot), 'packet_sha256': digest(packet.model_dump(mode='json')),
               'local_packet': packet.model_dump(mode='json'),
               'context': {'context_id': context_id, 'owner_scope_hash': scope, 'request_hash': request_hash,
                           'plan': plan.model_dump(mode='json'), 'fixture_only': False},
               'local_source': {'kind': 'versioned_code_catalogue', 'version': VERSION, 'sha256': CATALOG_DIGEST}}
    if 'request_coverage' in item:
        archive['local_source']['coverage_policy_digest'] = POLICY_DIGEST
    return packet, envelope, archive


def validate_row(row: dict, packet: StandardDataPacket[dict]) -> None:
    if (not is_local(packet) or row['admission_ref'] != 'local_response_v1:' + digest(packet.data['binding'])
            or row['source_digest'] != CATALOG_DIGEST):
        raise RuntimeFailure(503, ERROR)


def verify(
    *, run: UUID, owner: UUID, turn: dict, packet: StandardDataPacket[dict],
    payload: dict, archive: dict, master: Any, quote_enabled: bool,
) -> None:
    if packet.as_of < turn['created_at'] or digest(turn['request_body']) != turn['request_hash']:
        raise RuntimeFailure(503, ERROR)
    expected_packet, expected_answer, expected_archive = build(
        run=run, owner=owner, request_hash=turn['request_hash'], query=turn['request_body']['query'],
        plan=RoutePlan.model_validate(turn['route_plan']), master=master, as_of=packet.as_of,
        answer_id=payload['answer_id'], quote_enabled=quote_enabled,
    )
    if (expected_packet.model_dump(mode='json') != packet.model_dump(mode='json')
            or expected_answer.model_dump(mode='json') != payload or expected_archive != archive
            or turn['model_status'] != 'disabled' or turn['answer_completeness'] != packet.answer_completeness.value):
        raise RuntimeFailure(503, ERROR)
