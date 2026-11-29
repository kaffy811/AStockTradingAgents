"""Scoped stock-analysis client; never enables paid chat or report generation.

Redis limits bound actual attempts, including failures with unknown upstream
outcomes. They are operational call limits, not the full-report token ledger.
Provider instructions and credentials never enter the quota keys or logs.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
from datetime import datetime, timezone
from uuid import UUID, uuid4

import redis

from app.core.config import settings
from app.llm.base import BaseLLMClient
from app.llm.gemini_client import GeminiClient

log = logging.getLogger(__name__)

_ADMIT = """
local t = redis.call('TIME')
local now = tonumber(t[1])
redis.call('ZREMRANGEBYSCORE', KEYS[3], '-inf', now)
redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', now)
if tonumber(redis.call('GET', KEYS[1]) or '0') >= tonumber(ARGV[1])
or tonumber(redis.call('GET', KEYS[2]) or '0') >= tonumber(ARGV[2])
or redis.call('ZCARD', KEYS[3]) >= tonumber(ARGV[3])
or redis.call('ZCARD', KEYS[4]) >= tonumber(ARGV[4]) then return 0 end
redis.call('INCR', KEYS[1]); redis.call('EXPIRE', KEYS[1], 172800)
redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], 172800)
redis.call('ZADD', KEYS[3], now + 120, ARGV[5])
redis.call('ZADD', KEYS[4], now + 120, ARGV[5])
redis.call('EXPIRE', KEYS[3], 240); redis.call('EXPIRE', KEYS[4], 240)
return 1
"""
_RELEASE = """
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
"""


class StockGeminiClient(BaseLLMClient):
    def __init__(self, actor_id: str) -> None:
        actor = str(UUID(actor_id))
        if not settings.stock_analysis_enabled:
            raise RuntimeError("STOCK_ANALYSIS_DISABLED")
        self._inner = GeminiClient(api_key=settings.stock_analysis_gemini_api_key or "")
        self._inner._max_tokens = settings.stock_analysis_max_completion_tokens
        self._actor = hashlib.sha256(actor.encode()).hexdigest()
        self._attempts = 0
        self._lock = threading.Lock()

    def _redis(self) -> redis.Redis:
        if not settings.redis_url:
            raise RuntimeError("STOCK_ANALYSIS_QUOTA_UNAVAILABLE")
        return redis.Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)

    def _keys(self) -> list[str]:
        day = datetime.now(timezone.utc).strftime("%Y%m%d")
        prefix = f"ta:{settings.app_env}:stock-model"
        return [f"{prefix}:day:{day}:global", f"{prefix}:day:{day}:{self._actor}",
                f"{prefix}:active:global", f"{prefix}:active:{self._actor}"]

    def chat(self, messages: list[dict], *, temperature: float = 0.3,
             model: str | None = None) -> str:
        if model is not None and model != settings.gemini_model:
            raise ValueError("STOCK_ANALYSIS_MODEL_OVERRIDE_REJECTED")
        if len(json.dumps(messages, ensure_ascii=False).encode()) > 65536:
            raise ValueError("STOCK_ANALYSIS_CONTEXT_LIMIT")
        with self._lock:
            if self._attempts >= settings.stock_analysis_max_calls_per_run:
                raise RuntimeError("STOCK_ANALYSIS_RUN_CALL_LIMIT")
            self._attempts += 1
        nonce, keys = uuid4().hex, self._keys()
        connection = None
        try:
            try:
                connection = self._redis()
                admitted = connection.eval(
                    _ADMIT, 4, *keys, settings.stock_analysis_global_daily_calls,
                    settings.stock_analysis_user_daily_calls,
                    settings.stock_analysis_global_concurrency,
                    settings.stock_analysis_user_concurrency, nonce,
                )
            except Exception as exc:
                log.warning("Stock model admission unavailable type=%s", type(exc).__name__)
                raise RuntimeError("STOCK_ANALYSIS_QUOTA_UNAVAILABLE") from None
            if admitted != 1:
                raise RuntimeError("STOCK_ANALYSIS_CALL_LIMIT")
            # No SDK retries. Unknown failures retain both attempt counts and
            # the concurrency lease until expiry; never blindly refund/retry.
            answer = self._inner.chat(messages, temperature=temperature, model=model)
            try:
                connection.eval(_RELEASE, 2, *keys[2:], nonce)
            except Exception as exc:
                log.warning("Stock model release deferred type=%s", type(exc).__name__)
            return answer
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    log.warning("Stock quota connection cleanup deferred")

    async def achat_flash(self, messages: list[dict], *, temperature: float = 0.3,
                          model: str | None = None) -> str:
        return await asyncio.to_thread(self.chat, messages, temperature=temperature, model=model)
