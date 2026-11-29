"""Distributed admission shared by both authenticated report entry points."""
from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, NotRequired, TypedDict, Unpack
from uuid import UUID, uuid4

from app.core.config import settings
from app.core.request_deadline import remaining_seconds
from app.services import rate_limit_service as limits

log = logging.getLogger(__name__)

# All keys use the same cluster slot. Redis time prevents worker clock skew.
_RESERVE = """
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
for i = 1, 2 do redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now) end
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', now - 3600000)
for i = 1, 3 do
    if redis.call('ZCARD', KEYS[i]) >= tonumber(ARGV[i+1]) then return i end
end
for i = 1, 2 do
    redis.call('ZADD', KEYS[i], now + 150000, ARGV[1])
    redis.call('PEXPIRE', KEYS[i], 150000)
end
redis.call('ZADD', KEYS[3], now, ARGV[1])
redis.call('PEXPIRE', KEYS[3], 3600000)
return 0
"""
_RELEASE = """
for i = 1, 2 do redis.call('ZREM', KEYS[i], ARGV[1]) end
return 1
"""


@asynccontextmanager
async def report_generation_admission(
    actor: str, *, ip: str | None = None,
    global_concurrency: int | None = None, user_concurrency: int | None = None,
) -> AsyncIterator[limits.RateLimitResult]:
    """Reserve before generation; release concurrency slots even on cancellation."""
    try:
        principal = str(UUID(str(actor)))
    except (ValueError, TypeError):
        yield limits.RateLimitResult(False, 0, 0, 0, 0, None)
        return
    try:
        async with asyncio.timeout(remaining_seconds(2.0)):
            decision = await limits.check_rate_limit(user_id=principal, session_id=None, ip=ip)
    except TimeoutError:
        decision = limits.RateLimitResult(False, 0, 0, 0, 0, 30, True)
    if not decision.allowed or not settings.enable_report_chat_rate_limit:
        yield decision
        return

    redis = await limits._get_redis()
    actor_key = hashlib.sha256(principal.encode()).hexdigest()
    keys = ("rl:{report-generation}:global", f"rl:{{report-generation}}:actor:{actor_key}")
    lease = uuid4().hex
    try:
        async with asyncio.timeout(remaining_seconds(2.0)):
            if redis is None:
                raise ConnectionError("report generation admission unavailable")
            rejected = int(await redis.eval(
                _RESERVE, 3, *keys, "rl:{report-generation}:admitted",
                lease, max(1, min(settings.report_chat_global_concurrency,
                                 global_concurrency or settings.report_chat_global_concurrency)),
                max(1, min(settings.report_chat_user_concurrency,
                           user_concurrency or settings.report_chat_user_concurrency)),
                max(1, settings.report_chat_global_per_hour),
            ))
    except Exception as exc:
        log.warning("report_generation_admission_failed error_class=%s", type(exc).__name__)
        yield replace(decision, allowed=False, retry_after_seconds=30, service_unavailable=True)
        return
    if rejected:
        yield replace(decision, allowed=False, retry_after_seconds=60 if rejected == 3 else 5)
        return
    try:
        yield decision
    finally:
        try:
            async with asyncio.timeout(1.0):
                await redis.eval(_RELEASE, 2, *keys, lease)
        except Exception as exc:
            log.warning("report_generation_lease_release_failed error_class=%s", type(exc).__name__)

class ReportGenerationRequest(TypedDict):
    market: str
    symbol: str
    question: str
    db: Any
    ts_code: NotRequired[str]
    stock_name: NotRequired[str | None]
    report_types: NotRequired[list[str] | None]
    years: NotRequired[list[int] | None]
    report_id: NotRequired[int | None]
    top_k: NotRequired[int]
    force_refresh: NotRequired[bool]
    session_id: NotRequired[str | None]
    use_memory: NotRequired[bool]
    event_callback: NotRequired[Any]
    intent_type: NotRequired[str]
    trace_recorder: NotRequired[Any]


async def generate_report_answer(
    actor: str, *, ip: str | None = None, **request: Unpack[ReportGenerationRequest],
) -> tuple[limits.RateLimitResult, dict | None]:
    """Public entry points use this service rather than invoking the agent."""
    from app.core.report_qa_access import report_qa_enabled, disabled_result
    if not report_qa_enabled():
        return limits.RateLimitResult(True, 0, 0, 0, 0, None), disabled_result()
    from app.agent.report_chat_copilot_agent import ReportChatCopilotAgent, _make_error_result

    async with report_generation_admission(actor, ip=ip) as admission:
        if not admission.allowed:
            return admission, None
        try:
            return admission, await ReportChatCopilotAgent().chat(**request)
        except Exception as exc:
            log.error("report_generation_failed error_class=%s", type(exc).__name__)
            return admission, {
                **_make_error_result(errors=["service_unavailable"]),
                "status": "failed", "error_code": "INTERNAL_ERROR",
            }
