"""Injectable API boundary. Not mounted until the real runtime is accepted.

Authentication MUST be the existing server-verified user dependency; never a
user ID taken from JSON. SSE and JSON share runtime.accept and the same key.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol, Literal
import logging
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import model_validator
from .claims import AnswerEnvelope, UUIDString
from .contracts import StrictModel
from fastapi.responses import JSONResponse, StreamingResponse

from .contracts import ChatRequest
from .streaming import CommittedEvent, delivered_events

log = logging.getLogger(__name__)


class TurnStatus(StrictModel):
    run_id: UUIDString
    execution_status: Literal['queued','running','succeeded','failed','cancelled']
    answer_completeness: Literal['answered','partial','needs_clarification','unavailable']
    model_status: Literal['enabled','disabled','quota_limited','provider_error']
    answer_id: UUIDString | None
    result: AnswerEnvelope | None
    last_seq: int

    @model_validator(mode='after')
    def answer_binding(self):
        if self.execution_status=='succeeded':
            if not self.result or self.result.answer_id!=self.answer_id or self.result.turn_request_id!=self.run_id:
                raise ValueError('STATUS_ANSWER_BINDING_FAILURE')
        elif self.answer_id is not None or self.result is not None:
            raise ValueError('STATUS_UNCOMMITTED_RESULT')
        return self


class TurnReceipt(StrictModel):
    run_id: UUIDString
    status_url: str


class ChatRuntime(Protocol):
    async def accept(self, owner: UUID, key: UUID, body: ChatRequest) -> UUID:
        """One PG transaction: owner, key/hash, context CAS and dispatch outbox."""
        ...

    async def status(self, owner: UUID, run_id: UUID) -> dict:
        """Return only owned persisted state; verify archived answer hash."""
        ...

    async def evidence(self, owner: UUID, run_id: UUID) -> dict:
        ...

    def events(self, owner: UUID, run_id: UUID, after_seq: int) -> AsyncIterator[CommittedEvent]:
        """Read committed outbox; never initiate provider/model work on resume."""
        ...


class RuntimeFailure(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status, self.code = status, code
        super().__init__(code)


def build_router(runtime: ChatRuntime, authenticate: Callable[..., Awaitable[UUID]]) -> APIRouter:
    router = APIRouter(prefix='/api/v2/chat', tags=['AI Engine V2'], responses={401:{'description':'AUTH_REQUIRED'},403:{'description':'OWNER_OR_ENTITLEMENT_DENIED'},409:{'description':'IDEMPOTENCY_PAYLOAD_CONFLICT / CONTEXT_VERSION_CONFLICT / EVENT_CURSOR_MISMATCH'},503:{'description':'RUNTIME_UNAVAILABLE / DATA_NOT_PUBLISHED'}})

    async def register(owner: UUID, key: UUID, body: ChatRequest) -> UUID:
        try:
            return await runtime.accept(owner, key, body)
        except RuntimeFailure as exc:
            raise HTTPException(exc.status, {'error_code': exc.code, 'message': '请求未通过核验，请按原任务查询状态。', 'retryable': False}) from None
        except Exception as exc:
            log.warning('V2 runtime unavailable type=%s', type(exc).__name__)
            raise HTTPException(503, {'error_code': 'RUNTIME_UNAVAILABLE', 'retryable': False}) from None

    async def read(owner: UUID, run_id: UUID) -> dict:
        try:
            return TurnStatus.model_validate(await runtime.status(owner, run_id)).model_dump(mode='json')
        except RuntimeFailure as exc:
            raise HTTPException(exc.status, {'error_code': exc.code, 'message': '请求未通过核验，请按原任务查询状态。', 'retryable': False}) from None
        except Exception as exc:
            log.warning('V2 runtime unavailable type=%s', type(exc).__name__)
            raise HTTPException(503, {'error_code': 'RUNTIME_UNAVAILABLE', 'retryable': False}) from None

    def stream(owner: UUID, run: UUID, after: int, answer_id: str | None = None) -> StreamingResponse:
        return StreamingResponse(delivered_events(runtime.events(owner, run, after), after_seq=after, committed_answer_id=answer_id, expected_run_id=str(run)),
                 media_type='text/event-stream', headers={'Cache-Control': 'no-store',
                 'X-Accel-Buffering': 'no', 'X-Run-ID': str(run)})

    @router.post('/turns', status_code=202, response_model=TurnReceipt)
    async def create_turn(body: ChatRequest, owner: UUID = Depends(authenticate),
                          key: UUID = Header(alias='Idempotency-Key')) -> JSONResponse:
        run = await register(owner, key, body)
        return JSONResponse({'run_id': str(run), 'status_url': f'/api/v2/chat/runs/{run}'}, status_code=202)

    @router.post('/stream')
    async def create_stream(body: ChatRequest, owner: UUID = Depends(authenticate),
                            key: UUID = Header(alias='Idempotency-Key')) -> StreamingResponse:
        run = await register(owner, key, body)
        state = await read(owner, run)
        return stream(owner, run, 0, state.get("answer_id"))

    @router.get('/runs/{run_id}', response_model=TurnStatus)
    async def status(run_id: UUID, owner: UUID = Depends(authenticate)) -> dict:
        return await read(owner, run_id)

    @router.get('/runs/{run_id}/events')
    async def resume(run_id: UUID, owner: UUID = Depends(authenticate),
                     cursor: str | None = Header(default=None, alias='Last-Event-ID')) -> StreamingResponse:
        state = await read(owner, run_id)
        after = 0
        if cursor:
            prefix, sep, value = cursor.rpartition(':')
            if not sep or prefix != str(run_id) or not value.isascii() or not value.isdigit() or len(value) > 10:
                raise HTTPException(409, {'error_code': 'EVENT_CURSOR_MISMATCH'})
            after = int(value)
            if after > state['last_seq']:
                raise HTTPException(409, {'error_code': 'EVENT_CURSOR_MISMATCH'})
        return stream(owner, run_id, after, state.get("answer_id"))

    @router.get('/runs/{run_id}/evidence')
    async def evidence(run_id: UUID, owner: UUID = Depends(authenticate)) -> dict:
        await read(owner, run_id)
        try:
            return await runtime.evidence(owner, run_id)
        except RuntimeFailure as exc:
            raise HTTPException(exc.status, {'error_code': exc.code}) from None

    return router
