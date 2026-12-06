"""Short-lived NullPool bridge for legacy synchronous HTTP workers."""

from __future__ import annotations

import asyncio
from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.services.provider_request_budget import (
    PostgresAccountPermit,
    ProviderBudgetError,
)


def legacy_budget(
    operation: str, token: str, request_id: UUID, **kwargs: object
) -> object:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise ProviderBudgetError("SYNC_PROVIDER_REQUIRES_WORKER_THREAD")

    async def perform() -> object:
        engine = create_async_engine(
            settings.database_url,
            poolclass=NullPool,
            hide_parameters=True,
            connect_args={"statement_cache_size": 0, "command_timeout": 8},
        )
        try:
            permit = PostgresAccountPermit(
                async_sessionmaker(engine, expire_on_commit=False),
                settings.tushare_account_ref,
                token,
            )
            if operation == "reserve":
                return await permit.reserve(request_id, **kwargs)
            if operation == "outcome":
                return await permit.outcome(request_id, **kwargs)
            raise ProviderBudgetError("PROVIDER_OPERATION_INVALID")
        finally:
            await engine.dispose()

    return asyncio.run(perform())
