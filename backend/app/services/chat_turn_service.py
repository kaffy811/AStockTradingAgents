"""Claim a chat turn once and publish only its committed result."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.chat_orchestrator import OrchestratorResult, _write_memory_from_result
from app.core.request_deadline import request_deadline
from app.models.chat import (
    ChatEvidenceSnapshot, ChatMessage, ChatMessageSendRequest, ChatSession, ChatTurn, ChatTurnView,
)
from app.services import chat_service
from app.services.chat_evidence import verify_message_evidence

log = logging.getLogger(__name__)
_EXECUTION_SECONDS = 55.0
_DB_SECONDS = 8.0
_LEASE_SECONDS = 75
_UNAVAILABLE_ANSWER = "本次回答生成失败，请重新发起。"


class ChatTurnError(Exception):
    def __init__(self, status: int, code: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class TurnClaim:
    view: ChatTurnView
    session_id: uuid.UUID
    user_id: uuid.UUID
    version: int
    acquired: bool
    title: str | None = None


Progress = Callable[[str, dict], Awaitable[None]]
Orchestrate = Callable[..., Awaitable[OrchestratorResult]]


def request_fingerprint(body: ChatMessageSendRequest) -> str:
    canonical = json.dumps([body.content, body.output_language], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ChatTurnService:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions

    async def _now(self, db: AsyncSession) -> datetime:
        return await db.scalar(select(func.clock_timestamp()))

    async def _lock_session(self, db: AsyncSession, sid: uuid.UUID, uid: uuid.UUID) -> None:
        # Always acquire the session before the turn. NO KEY UPDATE stays compatible
        # with the KEY SHARE acquired by message foreign keys.
        stmt = select(ChatSession.id).where(
            ChatSession.id == sid, ChatSession.user_id == uid, ChatSession.status != "deleted",
        ).with_for_update(key_share=True)
        if (await db.execute(stmt)).scalar_one_or_none() is None:
            raise ChatTurnError(404, "CHAT_SESSION_NOT_AVAILABLE")

    async def _read(
        self, db: AsyncSession, sid: uuid.UUID, uid: uuid.UUID, key: uuid.UUID, fingerprint: str | None = None,
    ) -> tuple[ChatTurn, ChatTurnView]:
        stmt = (
            select(ChatTurn, ChatMessage, ChatEvidenceSnapshot, func.clock_timestamp())
            .join(ChatSession, ChatTurn.session_id == ChatSession.id)
            .outerjoin(ChatMessage, and_(
                ChatMessage.id == ChatTurn.assistant_message_id, ChatMessage.session_id == sid,
                ChatMessage.user_id == uid, ChatMessage.role == "assistant",
            ))
            .outerjoin(ChatEvidenceSnapshot, ChatEvidenceSnapshot.message_id == ChatMessage.id)
            .where(
                ChatTurn.session_id == sid, ChatTurn.user_id == uid, ChatTurn.client_turn_id == key,
                ChatSession.user_id == uid, ChatSession.status != "deleted",
            )
        )
        row = (await db.execute(stmt)).one_or_none()
        if row is None:
            raise ChatTurnError(404, "CHAT_TURN_NOT_FOUND")
        turn, message, evidence, now = row
        if fingerprint is not None and not hmac.compare_digest(turn.request_sha256, fingerprint):
            raise ChatTurnError(409, "CHAT_TURN_REQUEST_CONFLICT")
        status, error = turn.status, turn.error_code
        if status == "running" and turn.deadline_at <= now:
            status, error = "interrupted", "CHAT_TURN_DEADLINE_EXCEEDED"
        result = None
        if status == "completed":
            if message is None or not turn.user_message_id:
                raise ChatTurnError(503, "CHAT_TURN_RESULT_UNAVAILABLE")
            try:
                verify_message_evidence(message, evidence)
            except ValueError:
                raise ChatTurnError(503, "CHAT_EVIDENCE_INTEGRITY_FAILURE") from None
            result = chat_service.project_chat_answer(message, turn.user_message_id)
        return turn, ChatTurnView(
            turn_id=turn.id, client_turn_id=key, status=status, deadline_at=turn.deadline_at,
            message_id=turn.user_message_id, error_code=error, result=result,
        )

    async def read(self, sid: uuid.UUID, uid: uuid.UUID, key: uuid.UUID) -> ChatTurnView:
        async with asyncio.timeout(_DB_SECONDS), self.sessions() as db:
            _, view = await self._read(db, sid, uid, key)
        return view

    async def register(self, sid: uuid.UUID, uid: uuid.UUID, body: ChatMessageSendRequest) -> TurnClaim:
        key = body.client_turn_id or uuid.uuid4()
        turn_id = uuid.uuid4()
        fingerprint = request_fingerprint(body)
        async with asyncio.timeout(_DB_SECONDS), self.sessions.begin() as db:
            await self._lock_session(db, sid, uid)
            now = await self._now(db)
            deadline = now + timedelta(seconds=_LEASE_SECONDS)
            stmt = insert(ChatTurn).values(
                id=turn_id, session_id=sid, user_id=uid, client_turn_id=key, request_sha256=fingerprint,
                status="running", version=1, deadline_at=deadline,
            ).on_conflict_do_nothing(constraint="uq_chat_turn_owner_session_client").returning(ChatTurn.id)
            if (await db.execute(stmt)).scalar_one_or_none() is None:
                prior, view = await self._read(db, sid, uid, key, fingerprint)
                if prior.status == "running" and view.status == "interrupted":
                    prior.status = view.status
                    prior.error_code = view.error_code
                    prior.finished_at = await self._now(db)
                    prior.version += 1
                return TurnClaim(view, sid, uid, prior.version, False)
            message = await chat_service.save_user_message(db, sid, uid, body.content, body.output_language)
            message.msg_metadata = {**(message.msg_metadata or {}), "turn_id": str(turn_id), "client_turn_id": str(key)}
            turn = await db.get(ChatTurn, turn_id)
            turn.user_message_id = message.id
            title = await chat_service.maybe_update_session_title(db, sid, body.content)
            view = ChatTurnView(
                turn_id=turn_id, client_turn_id=key, status="running", deadline_at=deadline, message_id=message.id,
            )
        return TurnClaim(view, sid, uid, 1, True, title)

    async def _claim_for_write(self, db: AsyncSession, claim: TurnClaim) -> ChatTurn | None:
        await self._lock_session(db, claim.session_id, claim.user_id)
        stmt = select(ChatTurn).where(
            ChatTurn.id == claim.view.turn_id, ChatTurn.version == claim.version,
            ChatTurn.status == "running",
        ).with_for_update(key_share=True)
        return (await db.execute(stmt)).scalar_one_or_none()

    async def _complete(
        self, claim: TurnClaim, body: ChatMessageSendRequest, result: OrchestratorResult,
    ) -> ChatTurnView:
        async with asyncio.timeout(_DB_SECONDS), self.sessions.begin() as db:
            turn = await self._claim_for_write(db, claim)
            if turn is None:
                raise ChatTurnError(409, "CHAT_TURN_CLAIM_CLOSED")
            now = await self._now(db)
            if turn.deadline_at <= now:
                raise TimeoutError("CHAT_TURN_DEADLINE_EXCEEDED")

            answer = str(result.answer or "").strip()
            meta = dict(result.metadata or {})
            if not answer and not result.confirmation:
                answer = _UNAVAILABLE_ANSWER
                meta.update(status="failed", error_code="EMPTY_FINAL_ANSWER")
            meta.update(turn_id=str(turn.id), client_turn_id=str(turn.client_turn_id))
            checked = OrchestratorResult(
                answer=answer, tool_events=result.tool_events, cards=result.cards,
                confirmation=result.confirmation, metadata=meta,
            )
            message = await chat_service.save_assistant_message(
                db=db, session_id=claim.session_id, user_id=claim.user_id, answer=answer,
                tool_events=checked.tool_events, cards=checked.cards, confirmation=checked.confirmation,
                output_language=body.output_language, extra_metadata=meta,
            )
            if meta.get("_pending_memory_update"):
                await _write_memory_from_result(
                    db, claim.session_id, claim.user_id, body.content, checked, body.output_language, strict=True,
                )
            await chat_service.update_session_last_message(db, claim.session_id)
            now = await self._now(db)
            if turn.deadline_at <= now:
                raise TimeoutError("CHAT_TURN_DEADLINE_EXCEEDED")
            turn.status = "completed"
            turn.finished_at = now
            turn.assistant_message_id = message.id
            turn.version += 1
            view = claim.view.model_copy(update={
                "status": "completed", "result": chat_service.project_chat_answer(message, turn.user_message_id),
            })
        return view

    async def _settle(self, claim: TurnClaim, *, status: str, code: str) -> ChatTurnView:
        try:
            async with asyncio.timeout(_DB_SECONDS), self.sessions.begin() as db:
                turn = await self._claim_for_write(db, claim)
                if turn is not None:
                    now = await self._now(db)
                    expired = turn.deadline_at <= now
                    turn.status = "interrupted" if expired else status
                    turn.error_code = "CHAT_TURN_DEADLINE_EXCEEDED" if expired else code
                    turn.finished_at = now
                    turn.version += 1
        except ChatTurnError:
            raise
        except Exception:
            # Commit may already have reached PostgreSQL. Reconcile through a fresh read.
            log.warning("chat_turn_settle_uncertain turn_id=%s code=%s", claim.view.turn_id, code)
        return await self.read(claim.session_id, claim.user_id, claim.view.client_turn_id)

    async def interrupt(self, claim: TurnClaim) -> None:
        if claim.acquired:
            try:
                await self._settle(claim, status="interrupted", code="CHAT_TURN_DISCONNECTED")
            except Exception as exc:
                log.info("chat_turn_disconnect_reconcile turn_id=%s error_class=%s", claim.view.turn_id, type(exc).__name__)

    async def execute(
        self, claim: TurnClaim, body: ChatMessageSendRequest, orchestrate: Orchestrate,
        progress: Progress | None = None,
    ) -> ChatTurnView:
        if not claim.acquired:
            return claim.view
        try:
            async with request_deadline(_EXECUTION_SECONDS), self.sessions() as db:
                if claim.view.deadline_at <= await self._now(db):
                    raise TimeoutError("CHAT_TURN_DEADLINE_EXCEEDED")
                await db.rollback()  # The lease clock read is complete; return its connection before routing.
                result = await orchestrate(
                    content=body.content, db=db, user_id=claim.user_id, output_language=body.output_language,
                    session_id=claim.session_id, event_callback=progress, defer_memory_write=True,
                )
                await db.rollback()
            result.metadata["streamed"] = progress is not None
            view = await self._complete(claim, body, result)
            if progress and result.metadata.get("data_quality"):
                from app.agents.financial_safety_postprocessor import sanitize_financial_answer

                await progress("data_quality_update", sanitize_financial_answer({
                    "data_quality": result.metadata["data_quality"],
                    "sources": result.metadata.get("sources_c27") or [],
                }))
            return view
        except asyncio.CancelledError:
            await self.interrupt(claim)
            raise
        except Exception as exc:
            if isinstance(exc, ChatTurnError):
                code = exc.code
            elif isinstance(exc, TimeoutError):
                code = "CHAT_REQUEST_TIMEOUT"
                from app.agents.chat_streaming import _record_shadow_timeout_diagnostic

                _record_shadow_timeout_diagnostic(
                    raw_query=body.content, conversation_id=str(claim.session_id), user_id=str(claim.user_id),
                )
            elif isinstance(exc, ValueError) and str(exc) in {"CHAT_CONTEXT_VERSION_CONFLICT", "CHAT_CONTEXT_STALE_TURN"}:
                code = "CHAT_CONTEXT_CHANGED_RETRY"
            elif isinstance(exc, ValueError) and str(exc) == "CHAT_SESSION_NOT_AVAILABLE":
                code = "CHAT_SESSION_NOT_AVAILABLE"
            else:
                code = "CHAT_TURN_EXECUTION_FAILED"
            log.warning("chat_turn_failed turn_id=%s code=%s error_class=%s", claim.view.turn_id, code, type(exc).__name__)
            return await self._settle(claim, status="failed", code=code)
