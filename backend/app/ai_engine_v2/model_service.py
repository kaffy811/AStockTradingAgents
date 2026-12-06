"""Explanation only after a durable, exact-request budget reservation.

The real Gemini/budget adapter is deliberately NOT auto-wired. Never borrow
STOCK_ANALYSIS_GEMINI_API_KEY or enable the paused report/full-report channel.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import logging
from typing import Protocol
from uuid import UUID

from .contracts import ModelStatus
from .claims import AnswerProposal
from .renderer import RenderResult, TrustedFacts, pure_template_fallback, render_and_guardrail

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModelResult:
    answer: RenderResult
    model_status: ModelStatus


class ReservedModelCall(Protocol):
    async def generate_once(self, *, owner_id: UUID, run_id: UUID,
                            request: bytes, output_limit: int) -> bytes:
        """Exact tokenizer -> atomic user/global reserve -> dispatch -> settle.

        Adapter must persist dispatch BEFORE network I/O, hold unknown outcomes,
        and disable SDK retries. Existing dispatched calls are never re-sent.
        """
        ...


def build_explanation_request(context: dict, templates: dict) -> bytes:
    """Minimize the external payload; audit owner/request identifiers stay local."""
    fields = ('context_id','user_query','plan','evidence','claim_contracts','missing_reason_codes',
              'counter_evidence','conflict_flag','enabled_capabilities','fixture_only')
    return json.dumps({'context':{key:context[key] for key in fields},'templates':templates},
                      ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',', ':')).encode()


async def explain(trusted: TrustedFacts, *, owner_id: UUID, run_id: UUID,
                  model: ReservedModelCall | None, timeout: float = 20) -> ModelResult:
    baseline = pure_template_fallback(trusted, reason='MODEL_DISABLED')
    if baseline.reason_code == 'EVIDENCE_REJECTED':
        return ModelResult(baseline, ModelStatus.DISABLED)
    if model is None or trusted.context.fixture_only:
        return ModelResult(pure_template_fallback(trusted, reason='MODEL_DISABLED'), ModelStatus.DISABLED)
    request = build_explanation_request(trusted.context.model_dump(mode='json'), trusted.templates)
    try:
        raw = await asyncio.wait_for(model.generate_once(owner_id=owner_id, run_id=run_id,
                                     request=request, output_limit=2048), timeout=timeout)
        result = render_and_guardrail(raw, trusted)
        return ModelResult(result, ModelStatus.ERROR if result.fallback else ModelStatus.ENABLED)
    except Exception as exc:
        # The adapter retains an unknown reservation if wait_for cancels the
        # local wait. Cancellation is not proof that the provider stopped.
        status = getattr(exc, 'status_code', None)
        code = 'MODEL_PAYMENT_REQUIRED' if status == 402 else 'MODEL_TIMEOUT' if isinstance(exc, TimeoutError) else 'MODEL_PROVIDER_ERROR'
        log.warning('V2 model fallback code=%s', code)
        return ModelResult(pure_template_fallback(trusted, reason=code), ModelStatus.QUOTA if status == 429 else ModelStatus.ERROR)
