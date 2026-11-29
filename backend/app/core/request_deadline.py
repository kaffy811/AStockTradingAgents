"""One absolute monotonic deadline shared by nested async capabilities."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from collections.abc import AsyncIterator

_deadline: ContextVar[float | None] = ContextVar("chat_request_deadline", default=None)


def remaining_seconds(maximum: float) -> float:
    deadline = _deadline.get()
    remaining = maximum if deadline is None else min(maximum, deadline - asyncio.get_running_loop().time())
    if remaining <= 0:
        raise TimeoutError("REQUEST_DEADLINE_EXCEEDED")
    return remaining


@asynccontextmanager
async def request_deadline(seconds: float) -> AsyncIterator[None]:
    if seconds <= 0:
        raise ValueError("deadline must be positive")
    loop = asyncio.get_running_loop()
    parent = _deadline.get()
    end = min(parent, loop.time() + seconds) if parent is not None else loop.time() + seconds
    token = _deadline.set(end)
    try:
        async with asyncio.timeout_at(end):
            yield
    finally:
        _deadline.reset(token)
