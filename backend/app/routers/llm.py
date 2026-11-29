import asyncio
import hashlib
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.core.config import settings
from app.core.database import get_redis
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_admin_user
from app.llm.factory import get_llm_client

router = APIRouter(prefix="/llm", tags=["llm"])
log = logging.getLogger(__name__)

_DIAGNOSTIC_BUDGET = """
for i = 1, 2 do
    if tonumber(redis.call('GET', KEYS[i]) or '0') >= tonumber(ARGV[i]) then
        return math.max(1, redis.call('TTL', KEYS[i]))
    end
end
for i = 1, 2 do
    if redis.call('INCR', KEYS[i]) == 1 then redis.call('EXPIRE', KEYS[i], 60) end
end
return 0
"""


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class ChatResponse(BaseModel):
    model: str
    reply: str


@router.post("/test", response_model=ChatResponse)
async def test_flash(
    body: ChatRequest,
    user: AuthPrincipal = Depends(get_admin_user),
):
    """Quick sanity-check using the configured default model."""
    await _reserve_diagnostic_call(str(user.id))
    return await _test_model(body.message)


@router.post("/test-pro", response_model=ChatResponse)
async def test_pro(
    body: ChatRequest,
    user: AuthPrincipal = Depends(get_admin_user),
):
    """Sanity-check using the configured analysis model."""
    await _reserve_diagnostic_call(str(user.id))
    return await _test_model(body.message, pro=True)


async def _reserve_diagnostic_call(user_id: str) -> None:
    actor = hashlib.sha256(user_id.encode()).hexdigest()
    scope = f"ta:{{llm-diagnostic:{settings.app_env}}}"
    try:
        redis = get_redis()
        if redis is None:
            raise ConnectionError("diagnostic budget unavailable")
        async with asyncio.timeout(2):
            retry_after = int(await redis.eval(_DIAGNOSTIC_BUDGET, 2, f"{scope}:{actor}", f"{scope}:global", 2, 10))
    except Exception as exc:
        log.warning("llm_diagnostic_budget_unavailable error_class=%s", type(exc).__name__)
        raise HTTPException(503, "LLM_DIAGNOSTIC_BUDGET_UNAVAILABLE") from None
    if retry_after:
        raise HTTPException(429, "LLM_DIAGNOSTIC_RATE_LIMITED", headers={"Retry-After": str(retry_after)})


async def _test_model(message: str, *, pro: bool = False) -> ChatResponse:
    try:
        client = get_llm_client()
        if settings.llm_provider.lower() == "gemini":
            model = settings.gemini_model
        else:
            model = settings.deepseek_pro_model if pro else settings.deepseek_default_model
        reply = await client.achat_flash([{"role": "user", "content": message}], model=model)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from None

    return ChatResponse(model=model, reply=reply)
