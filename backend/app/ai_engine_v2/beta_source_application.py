"""Private Beta source composition. Never imported by app.main or old routing."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException

from .api import RuntimeFailure, build_router
from .beta_source_store import BetaCaptureStore, BetaClosePackets, BetaSnapshotRequest
from .contracts import StandardDataPacket
from .postgres_runtime import PostgresTemplateRuntime
from .router import MasterIndex, MasterEntity


@dataclass(frozen=True)
class BetaSourceSlice:
    app: FastAPI
    runtime: PostgresTemplateRuntime
    packets: BetaClosePackets


def build_beta_source_slice(store: BetaCaptureStore,
                            authenticate: Callable[..., Awaitable[UUID]]) -> BetaSourceSlice:
    return _compose_beta_source_slice(store,authenticate,
        lambda sessions,master,packets:PostgresTemplateRuntime(sessions,master,source_packets=packets))


def _compose_beta_source_slice(store: BetaCaptureStore, authenticate: Callable[..., Awaitable[UUID]],
                              runtime_builder: Callable) -> BetaSourceSlice:
    scope = store.ledger.manifest.profile.scope
    master = MasterIndex(tuple(MasterEntity(r.entity_id, r.name, "instrument",
                        (r.symbol, r.ts_code), r.verified_at, datetime(2099,1,1,tzinfo=timezone.utc))
                        for r in scope.equities), version=scope.version+":"+scope.roster_sha256)
    packets = BetaClosePackets(store)
    runtime = runtime_builder(store.sessions, master, packets)
    app = FastAPI(title="Panxiao private Beta source acceptance", version="r2-unreleased")
    app.include_router(build_router(runtime, authenticate))

    @app.post("/api/v2/beta/close-snapshots", response_model=StandardDataPacket[dict])
    async def prepare(body: BetaSnapshotRequest, owner: UUID = Depends(authenticate)):
        try:
            return await packets.prepare(owner, body)
        except RuntimeFailure as exc:
            raise HTTPException(exc.status, {"error_code":exc.code,"retryable":False}) from None
        except (ValueError, KeyError, TypeError, OSError):
            raise HTTPException(503, {"error_code":"BETA_SOURCE_UNAVAILABLE","retryable":False}) from None

    return BetaSourceSlice(app, runtime, packets)
