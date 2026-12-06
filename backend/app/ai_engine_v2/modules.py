"""Independent module reads preserve valid quote/news when daily bars fail."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModuleResult:
    name: str
    data: Any
    execution_status: str
    completeness: str
    reason_code: str | None


async def read_modules(readers: dict[str, Callable[[], Awaitable[Any]]], *,
                       timeout: float = 2) -> tuple[ModuleResult, ...]:
    async def read(name: str, reader: Callable[[], Awaitable[Any]]) -> ModuleResult:
        try:
            value = await asyncio.wait_for(reader(), timeout)
            if value is None:
                return ModuleResult(name, None, 'succeeded', 'unavailable', 'NO_PUBLISHED_DATA')
            return ModuleResult(name, value, 'succeeded', 'complete', None)
        except Exception as exc:
            log.warning('V2 module read failed module=%s type=%s', name, type(exc).__name__)
            return ModuleResult(name, None, 'failed', 'unavailable', 'MODULE_TIMEOUT' if isinstance(exc, TimeoutError) else 'MODULE_SOURCE_ERROR')
    return tuple(await asyncio.gather(*(read(name, reader) for name, reader in readers.items())))
