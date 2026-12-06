"""Short write transactions with an independent session cleanup boundary."""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


@asynccontextmanager
async def write_transaction(
    sessions: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Always close the session, even if transaction exit raises after commit.

    Propagate errors and cancellation without retrying or undoing durable work.
    Callers recover by reading their existing idempotency key/run/fence. Keep
    provider I/O, stream delivery and poll waits outside this short transaction.
    """
    async with asyncio.timeout(3), sessions() as db, db.begin():
        yield db
