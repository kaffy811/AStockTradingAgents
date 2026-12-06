"""Deterministic delivery metadata for the single zero-model quote profile.

Used before commit and on replay. Saved envelopes and turn fields are not
authorities for freshness, coverage, actions or fulfillment; the admitted
packet and server-bound context are. No DB/provider/model I/O happens here.
"""
from __future__ import annotations

from typing import Any

from .api import RuntimeFailure
from .claims import AnswerEnvelope, EvidenceContext
from .contracts import StandardDataPacket

DELIVERY_ERROR = 'ANSWER_DELIVERY_BINDING_FAILURE'
RENDERER_VERSION = 'template_renderer_v2_r33'


def quote_delivery_fields(
    packet: StandardDataPacket[dict], context: EvidenceContext,
) -> dict[str, Any]:
    """Only metadata the current quote executor can truthfully deliver.

    It implements no actions, even if a context lists optional permitted action
    IDs. Future executors need separate assessed delivery profiles, not a wider
    action list or model-selected state in this one.
    """
    fulfillment = 'answered' if packet.completeness.value == 'complete' else 'partial'
    if (packet.completeness.value not in {'complete', 'partial'}
            or packet.execution_status.value != 'succeeded'
            or packet.answer_completeness.value != fulfillment
            or packet.model_status.value != 'disabled'
            or context.plan.decision != 'execute' or len(context.plan.tasks) != 1
            or context.plan.tasks[0].subtype != 'quote'
            or len(context.plan.tasks[0].targets) != 1
            or context.plan.tasks[0].targets[0].id != packet.entity_id
            or (context.coverage.valid, context.coverage.eligible)
                != (packet.coverage_ratio.valid, packet.coverage_ratio.eligible)):
        raise RuntimeFailure(503, DELIVERY_ERROR)
    return {
        'renderer_version': RENDERER_VERSION,
        'template_version': 'reviewed_quote_v1' if context.fixture_only else 'archived_close_v1',
        'outcomes': [{'task_id': context.plan.tasks[0].task_id, 'execution_state': 'succeeded',
                      'fulfillment_state': fulfillment, 'reason_codes': []}],
        'coverage': context.coverage.model_dump(mode='json'),
        'session_state': packet.trading_status.value,
        'freshness': packet.freshness.value,
        'completeness': packet.completeness.value,
        'model_state': packet.model_status.value,
        'action_ids': [],
    }


def validate_quote_delivery(
    envelope: AnswerEnvelope, packet: StandardDataPacket[dict], context: EvidenceContext,
) -> None:
    expected = quote_delivery_fields(packet, context)
    actual = envelope.model_dump(mode='json', include=set(expected))
    if actual != expected:
        raise RuntimeFailure(503, DELIVERY_ERROR)
