"""All-or-nothing claim validation, Decimal substitution, pure-template fallback."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from .claim_guard import GuardrailError, parse_proposal, render
from .claims import AnswerProposal, ClaimBlock, EvidenceContext

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TrustedFacts:
    """Only constructed from a server-reloaded admitted snapshot and permits.

    This class is not an HTTP request model and is never accepted from a client.
    """
    context: EvidenceContext
    templates: dict[str, str]
    allow_fixture_data: bool = False


@dataclass(frozen=True)
class RenderResult:
    blocks: tuple[dict[str, Any], ...]
    fallback: bool
    reason_code: str | None


def pure_template_fallback(trusted_facts: TrustedFacts, *, reason: str) -> RenderResult:
    context = trusted_facts.context
    try:
        blocks = []
        for i, permit in enumerate(context.claim_contracts):
            template_id = permit.allowed_template_ids[0]
            blocks.append(ClaimBlock(block_id=f'fallback_{i}', contract_id=permit.contract_id,
                          task_id=permit.task_id, subject_id=permit.subject_id, kind=permit.kind,
                          predicate=permit.predicate, template_id=template_id,
                          text=trusted_facts.templates[template_id], evidence_refs=permit.required_evidence_refs,
                          conflict_id=permit.conflict_id, required_capabilities=permit.required_capabilities))
        proposal = AnswerProposal(schema_version='assistant_answer.v2', context_id=context.context_id,
                                  blocks=blocks, missing_reason_codes=context.missing_reason_codes,
                                  action_ids=[])
        result = render(proposal, context, templates=trusted_facts.templates, allow_fixture_data=trusted_facts.allow_fixture_data)
        return RenderResult(tuple(result), True, reason)
    except (ValueError, KeyError, IndexError, ArithmeticError):
        # Even the fallback must not turn unverified data into financial prose.
        return RenderResult(({'block_id': 'unavailable', 'subject_id': '',
                              'text': '当前证据尚未完成核验，暂不发布具体数值。', 'evidence_refs': []},),
                            True, 'EVIDENCE_REJECTED')


def render_and_guardrail(llm_json: bytes | str | dict[str, Any],
                         trusted_facts: TrustedFacts) -> RenderResult:
    try:
        raw = (json.dumps(llm_json, ensure_ascii=False, allow_nan=False).encode()
               if isinstance(llm_json, dict) else llm_json.encode() if isinstance(llm_json, str) else llm_json)
        proposal = parse_proposal(raw)
        if re.search(r'胜率|backtest|win.?rate', '\n'.join(b.text for b in proposal.blocks), re.I):
            if 'backtest_win_rate' not in trusted_facts.context.enabled_capabilities:
                raise GuardrailError('BACKTEST_NOT_ENABLED')
        blocks = render(proposal, trusted_facts.context, templates=trusted_facts.templates, allow_fixture_data=trusted_facts.allow_fixture_data)
        return RenderResult(tuple(blocks), False, None)
    except (ValueError, TypeError, ArithmeticError, UnicodeError, RecursionError) as exc:
        # Codes are allowlisted; never log model text, prompts, provider bodies.
        code = str(exc) if isinstance(exc, GuardrailError) else 'OUTPUT_SCHEMA_INVALID'
        log.info('V2 model candidate rejected code=%s', code)
        return pure_template_fallback(trusted_facts, reason=code)
