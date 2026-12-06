"""Explicit private composition of source snapshots and the single V2 outbox.

Not imported or registered by app.main. Authentication is a server dependency;
HTTP never runs a worker, legacy dispatcher, provider request or paid model.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import logging
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .api import RuntimeFailure, build_router
from .contracts import StandardDataPacket
from .postgres_runtime import PostgresTemplateRuntime
from .published_sources import PublishedSourceAdapter
from .router import MasterIndex
from .source_packets import QuoteSnapshotRequest, SourceQuotePackets

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SourceQuoteSlice:
    app: FastAPI
    runtime: PostgresTemplateRuntime
    packets: SourceQuotePackets


def build_source_quote_slice(
    sessions: async_sessionmaker[AsyncSession], master: MasterIndex,
    adapter: PublishedSourceAdapter, authenticate: Callable[..., Awaitable[UUID]],
) -> SourceQuoteSlice:
    """Compose for isolation acceptance only, with one claim/commit authority."""
    packets = SourceQuotePackets(sessions, adapter)
    runtime = PostgresTemplateRuntime(sessions, master, source_packets=packets)
    app = FastAPI(title='Panxiao V2 private archived-close slice', version='unreleased-r37')
    app.include_router(build_router(runtime, authenticate))

    @app.post('/api/v2/source-quotes/snapshots', response_model=StandardDataPacket[dict])
    async def prepare_snapshot(
        body: QuoteSnapshotRequest, owner: UUID = Depends(authenticate),
    ) -> StandardDataPacket[dict]:
        try:
            return await packets.prepare(owner, body)
        except RuntimeFailure as exc:
            raise HTTPException(exc.status, {'error_code': exc.code, 'retryable': False}) from None
        except Exception as exc:
            log.warning('v2_source_snapshot_unavailable type=%s', type(exc).__name__)
            raise HTTPException(503, {'error_code': 'SOURCE_SNAPSHOT_UNAVAILABLE', 'retryable': False}) from None

    return SourceQuoteSlice(app=app, runtime=runtime, packets=packets)
