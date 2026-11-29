"""Every generation is preceded by an atomic account/global/run reservation.

These are full-analysis quotas, not a replacement for the legacy chat limits.
An ambiguous upstream outcome stays charged and is never automatically replayed.
"""
from __future__ import annotations

import asyncio
import time
import json
import logging
import os
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.llm.deepseek_client import NormalizedProviderError
from app.llm.factory import get_llm_client
from app.llm.gemini_client import ANALYSIS_ADAPTER_VERSION, analysis_wire_schema
from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisRun
from app.services.full_report.analysis_store import Sessions, bounded, event, fenced, now
from app.core.database import AsyncSessionLocal
from app.core.config import settings
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError
from app.services.full_report.analysis_contracts import PROMPT_VERSION, SupportReview, SynthesisDraft, UnitDraft
from app.services.full_report.analysis_quota_settlement import reconcile

log = logging.getLogger(__name__)


class AnalysisQuotaExceeded(ReviewError):
    def __init__(self, scope: str, dimension: str, used: int, requested: int, limit: int) -> None:
        super().__init__("ANALYSIS_QUOTA_EXCEEDED", 429)
        self.details = {"scope":scope,"dimension":dimension,"used":used,"requested":requested,"limit":limit}


def _limit(name: str, default: int) -> int:
    value = int(os.environ.get(name, str(getattr(settings,name.lower(),default))))
    if not 1 <= value <= 100_000_000:
        raise ReviewError("ANALYSIS_QUOTA_CONFIGURATION_INVALID", 503)
    return value


def reservation_size(request: dict[str,Any]) -> int:
    """Current runtime reservation rule, shared with the zero-provider planner."""
    cap=request.get('max_tokens')
    if type(cap) is not int or not 256 <= cap <= 8192:
        raise ReviewError('ANALYSIS_OUTPUT_LIMIT_INVALID',503)
    encoded=json.dumps(request,ensure_ascii=False,sort_keys=True).encode()
    estimate=len(encoded)+cap*2+2048
    if estimate>300_000:
        raise ReviewError('ANALYSIS_MODEL_CONTEXT_BOUND_EXCEEDED')
    return estimate


async def reserve(run_id: UUID, generation: int, call_key: str, request: dict[str, Any], *,
                  sessions: Sessions = AsyncSessionLocal,
                  equivalent_request: dict[str, Any] | None = None) -> tuple[UUID, dict[str, Any] | None]:
    cold = os.environ.get("FULL_ANALYSIS_COLD_ACCEPTANCE", "0")
    if cold not in {"0", "1"}:
        raise ReviewError("ANALYSIS_QUOTA_CONFIGURATION_INVALID", 503)
    hashes = [digest(request)]
    if equivalent_request is not None:
        canonical = {**equivalent_request, "messages": canonical_messages(equivalent_request["messages"])}
        if digest(canonical) != digest(request):
            raise ReviewError("ANALYSIS_CACHE_EQUIVALENCE_INVALID")
        hashes.append(digest(equivalent_request))
    estimate = reservation_size(request)
    async with sessions.begin() as db:
        await bounded(db)
        run = await fenced(db, run_id, generation)
        old = await db.scalar(select(FullAnalysisModelCall).where(FullAnalysisModelCall.run_id == run_id,
                         FullAnalysisModelCall.call_key == call_key).with_for_update(key_share=True))
        if old:
            if old.request_sha256 != digest(request):
                raise ReviewError("ANALYSIS_CALL_INPUT_CHANGED")
            if old.status == "succeeded":
                if old.response is None or digest(old.response) != old.response_sha256:
                    raise ReviewError("ANALYSIS_CALL_RESPONSE_INTEGRITY_FAILURE")
                return old.id, old.response
            if old.status != "retryable_rejection":
                raise ReviewError("ANALYSIS_PROVIDER_OUTCOME_UNCERTAIN_NO_REPLAY")
        if old is None and cold != "1":
            prior = await db.scalar(select(FullAnalysisModelCall).join(
                FullAnalysisRun, FullAnalysisRun.id == FullAnalysisModelCall.run_id).where(
                    FullAnalysisRun.owner_id == run.owner_id,
                    FullAnalysisModelCall.status == "succeeded",
                    FullAnalysisModelCall.request_sha256.in_(hashes))
                    .order_by(FullAnalysisModelCall.created_at.desc()).limit(1))
            if prior is not None:
                if prior.response is None or digest(prior.response) != prior.response_sha256:
                    raise ReviewError("ANALYSIS_CALL_RESPONSE_INTEGRITY_FAILURE")
                # Cache only the raw structured generation, scoped to this owner
                # and the complete exact request hash. Current validators still
                # execute; cached claims/approval states are never imported.
                call = FullAnalysisModelCall(run_id=run_id, call_key=call_key, generation=generation,
                    request_sha256=digest(request), reserved_tokens=1, used_tokens=0, status="succeeded",
                    response=prior.response, response_sha256=prior.response_sha256,
                    provider_metadata={"cache_from_call_id": str(prior.id), "provider_dispatched": False,
                                       "source_request_sha256": prior.request_sha256,
                                       "equivalence": "exact_or_canonical_json_key_order_only"})
                db.add(call)
                await db.flush()
                event(db, run, "model_response_reused", call_key=call_key, from_call_id=str(prior.id))
                return call.id, call.response
        day = now().date().isoformat()
        buckets = {
            f"global:{day}": (_limit("FULL_ANALYSIS_GLOBAL_DAILY_TOKENS", 12_000_000), 600),
            f"account:{run.owner_id}:{day}": (_limit("FULL_ANALYSIS_ACCOUNT_DAILY_TOKENS", 4_000_000), _limit("FULL_ANALYSIS_ACCOUNT_DAILY_CALLS",250)),
            f"run:{run.id}": (_limit("FULL_ANALYSIS_RUN_TOKENS", 2_000_000), 150),
        }
        limits = run.input_bundle.get('execution_limits', {})
        if 'run_tokens' in limits:
            cap = limits['run_tokens']
            if type(cap) is not int or cap < 1:
                raise ReviewError('ANALYSIS_RUN_BUDGET_INVALID', 503)
            buckets[f'run:{run.id}'] = (min(buckets[f'run:{run.id}'][0], cap), 150)
        from app.services.full_report.phase_budget import reservation_bucket
        phase = await reservation_bucket(db, run)
        if phase is not None:
            buckets[phase[0]] = (phase[1], 1_000_000)
        # Stable order across workers; optional cumulative phase is in this same transaction.
        for bucket in sorted(buckets):
            await db.execute(insert(FullAnalysisQuota).values(bucket=bucket, tokens=0, calls=0).on_conflict_do_nothing())
            quota = await db.scalar(select(FullAnalysisQuota).where(FullAnalysisQuota.bucket == bucket).with_for_update())
            if phase is not None and bucket == phase[0]:
                from app.services.full_report.phase_budget import policy, require_open
                await require_open(db, policy())
            token_cap, call_cap = buckets[bucket]
            if quota.tokens + estimate > token_cap:
                raise AnalysisQuotaExceeded(bucket.split(':')[0],"tokens",quota.tokens,estimate,token_cap)
            if quota.calls + 1 > call_cap:
                raise AnalysisQuotaExceeded(bucket.split(':')[0],"calls",quota.calls,1,call_cap)
            quota.tokens += estimate
            quota.calls += 1
        if old:
            call = old
            call.generation, call.status, call.reserved_tokens = generation, "reserved", estimate
            call.provider_metadata = {"reservation_buckets": sorted(buckets)}
        else:
            call = FullAnalysisModelCall(run_id=run_id, call_key=call_key, generation=generation,
                                        request_sha256=digest(request), reserved_tokens=estimate, status="reserved",
                                        provider_metadata={"reservation_buckets": sorted(buckets)})
            db.add(call)
        await db.flush()
        event(db, run, "model_reserved", call_key=call_key, reservation_id=str(call.id), reserved_tokens=estimate,
              quota_policy={k.split(":")[0]: {"token_cap": v[0], "call_cap": v[1]} for k, v in buckets.items()},
              cross_run_cache_disabled=cold == "1")
        call_id = call.id
    # Return only after commit. Any uncertainty/commit failure prevents dispatch.
    return call_id, None


async def settle(call_id: UUID, response: dict[str, Any] | None, error: NormalizedProviderError | None, *,
                 sessions: Sessions = AsyncSessionLocal) -> None:
    async with sessions.begin() as db:
        await bounded(db)
        call = await db.scalar(select(FullAnalysisModelCall).where(FullAnalysisModelCall.id == call_id).with_for_update())
        if call is None or call.status != "reserved":
            raise ReviewError("ANALYSIS_RESERVATION_NOT_PENDING")
        if response is not None:
            reservation_buckets = (call.provider_metadata or {}).get("reservation_buckets")
            call.status, call.response = "succeeded", response
            call.response_sha256 = digest(response)
            usage = response.get('usage_tokens')
            call.used_tokens = usage if type(usage) is int and usage >= 0 else None
            call.provider_metadata = {**{k: response.get(k) for k in ("upstream_model", "response_id")},
                                      "reservation_buckets": reservation_buckets,
                                      "transport": response.get("transport",{}),
                                      "usage_breakdown": response.get('usage_breakdown', {}),
                                      "elapsed_ms": response.get('elapsed_ms')}
            # Flush reserved->succeeded once; the settled-call trigger then keeps
            # this provider outcome immutable. Reconciliation inserts a new row.
            await db.flush()
            await reconcile(db, call)
            if call.used_tokens is None:
                run = await db.get(FullAnalysisRun, call.run_id)
                selected = run.input_bundle.get('execution_limits', {}).get('phase_policy')
                if selected:
                    await db.scalar(select(FullAnalysisQuota).where(
                        FullAnalysisQuota.bucket == f"phase:{selected['id']}").with_for_update())
                    db.add(FullAnalysisEvent(run_id=call.run_id, generation=call.generation,
                        kind='phase_provider_halted', details={'phase_id': selected['id'],
                            'safe_reason_code': 'CONFIRMED_RESPONSE_WITH_UNKNOWN_USAGE'}))
        else:
            # Only a definite rate-limit rejection is safe for a registered retry.
            call.status = "retryable_rejection" if error and error.record.http_status == 429 else "uncertain"
            call.provider_metadata = {**(error.record.to_dict() if error else {"safe_reason_code": "UNKNOWN_OUTCOME"}),
                                      "reservation_buckets": (call.provider_metadata or {}).get("reservation_buckets"),
                                      "transport": getattr(error,"safe_metadata",{}) if error else {}}
            if call.status == 'uncertain':
                run = await db.get(FullAnalysisRun, call.run_id)
                phase_policy = run.input_bundle.get('execution_limits', {}).get('phase_policy')
                if phase_policy:
                    await db.scalar(select(FullAnalysisQuota).where(
                        FullAnalysisQuota.bucket == f"phase:{phase_policy['id']}").with_for_update())
                    db.add(FullAnalysisEvent(run_id=call.run_id, generation=call.generation,
                        kind='phase_provider_halted', details={'phase_id': phase_policy['id'],
                            'safe_reason_code': error.record.safe_reason_code if error else 'UNKNOWN_OUTCOME'}))
        # Keep conservative charges even on rejection; never refund uncertain work.
        db.add(FullAnalysisEvent(
            run_id=call.run_id, generation=call.generation, kind="model_settled",
            details={"reservation_id": str(call.id), "status": call.status, "used_tokens": call.used_tokens}))


def canonical_messages(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{**m, "content": json.dumps(json.loads(m["content"]), ensure_ascii=False, sort_keys=True,
                                        separators=(",", ":"))} if m["role"] == "user" else m for m in messages]


def request_envelope(run: FullAnalysisRun, call_key: str, messages: list[dict[str,str]], max_tokens: int = 8192) -> tuple[dict[str,Any], Any, dict[str,Any] | None]:
    """Pure, hash-identical request construction; performs no registration/call."""
    legacy_messages = messages
    from app.services.full_report.execution_limits import output_limit
    max_tokens = output_limit(run.input_bundle, call_key, max_tokens)
    if run.input_bundle.get("prompt_version") in {"chapter-and-synthesis-v3-canonical", "chapter-and-synthesis-v4-canonical",
                                                "chapter-and-synthesis-v5-topic-contract", PROMPT_VERSION}:
        # JSONB may reorder object keys after a checkpoint. Canonical evidence
        # serialization keeps the exact provider request hash stable on resume.
        messages = canonical_messages(messages)
    schema = SupportReview if call_key.startswith("support:") else SynthesisDraft if call_key.startswith("synthesis:") else UnitDraft
    request = {"provider": run.provider, "model": run.model, "messages": messages, "max_tokens": max_tokens,
               "schema": analysis_wire_schema(schema), "validation_schema": schema.model_json_schema(),
               "adapter_version": ANALYSIS_ADAPTER_VERSION}
    equivalent = {**request, "messages": legacy_messages} if messages != legacy_messages else None
    return request, schema, equivalent


async def generate(run: FullAnalysisRun, call_key: str, messages: list[dict[str, str]], *, max_tokens: int = 8192,
                   sessions: Sessions = AsyncSessionLocal) -> dict[str, Any]:
    from app.services.full_report.paid_domain import dispatch_lease
    async with dispatch_lease(run, sessions=sessions) as lease:
        return await _generate_in_domain(run, call_key, messages, max_tokens=max_tokens, sessions=sessions, lease=lease)


async def _generate_in_domain(run: FullAnalysisRun, call_key: str, messages: list[dict[str, str]], *,
                              max_tokens: int, sessions: Sessions, lease: Any) -> dict[str, Any]:
    request, schema, equivalent = request_envelope(run,call_key,messages,max_tokens)
    messages,max_tokens = request['messages'],request['max_tokens']
    call_id, cached = await reserve(run.id, run.generation, call_key, request, equivalent_request=equivalent, sessions=sessions)
    if cached is not None:
        return cached["payload"]
    await lease.reserved(call_id)
    try:
        client = get_llm_client(run.provider)
        started = time.monotonic()
        async with asyncio.timeout(100):
            response = await client.analysis_json(messages, model=run.model, max_tokens=max_tokens, response_model=schema)
        response = {**response, 'elapsed_ms': round((time.monotonic() - started) * 1000)}
        await settle(call_id, response, None, sessions=sessions)
        await lease.settled(call_id)
        return response["payload"]
    except NormalizedProviderError as exc:
        await settle(call_id, None, exc, sessions=sessions)
        await lease.settled(call_id, require_definite=False)
        log.warning("Full analysis provider failure run=%s code=%s", run.id, exc.record.safe_reason_code)
        code = {402:"ANALYSIS_PROVIDER_PAYMENT_REQUIRED",429:"ANALYSIS_PROVIDER_RATE_LIMITED",
                503:"ANALYSIS_PROVIDER_UNAVAILABLE"}.get(exc.record.http_status,"ANALYSIS_PROVIDER_OUTCOME_UNCERTAIN")
        failure = ReviewError(code)
        failure.details = {"http_status":exc.record.http_status,"safe_reason_code":exc.record.safe_reason_code,
                           "transport":getattr(exc,"safe_metadata",{})}
        raise failure from None
    except (TimeoutError, ValueError, AttributeError):
        await settle(call_id, None, None, sessions=sessions)
        await lease.settled(call_id, require_definite=False)
        raise ReviewError("ANALYSIS_PROVIDER_OUTCOME_UNCERTAIN") from None
