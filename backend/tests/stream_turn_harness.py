"""Run the production SSE adapter with the old tests' borrowed DB substitute."""
from __future__ import annotations

from contextlib import aclosing, asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from app.agents.chat_streaming import stream_registered_turn
from app.models.chat import ChatMessageSendRequest, ChatTurnView
from app.routers import chat
from app.services import chat_service
from app.services.chat_turn_service import ChatTurnService, TurnClaim


class BorrowedSessions:
    def __init__(self, db):
        self.db = db

    @asynccontextmanager
    async def __call__(self):
        yield self.db

    @asynccontextmanager
    async def begin(self):
        try:
            yield self.db
            await self.db.commit()
        except BaseException:
            await self.db.rollback()
            raise


class InMemoryClaimService(ChatTurnService):
    """Substitute only the claim row and clock, then run the real final writer."""

    async def register(self, sid, uid, body):
        key, turn_id = uuid4(), uuid4()
        deadline = datetime.now(timezone.utc) + timedelta(seconds=75)
        async with self.sessions.begin() as db:
            message = await chat_service.save_user_message(db, sid, uid, body.content, body.output_language)
            update_title = chat_service.maybe_update_session_title
            title = await update_title(db, sid, body.content) if isinstance(update_title, AsyncMock) else None
        self.row = SimpleNamespace(
            id=turn_id, client_turn_id=key, deadline_at=deadline, status="running",
            user_message_id=message.id, version=1,
        )
        view = ChatTurnView(turn_id=turn_id, client_turn_id=key, status="running", deadline_at=deadline, message_id=message.id)
        return TurnClaim(view, sid, uid, 1, True, title if isinstance(title, str) else None)

    async def _now(self, db):
        return datetime.now(timezone.utc)

    async def _claim_for_write(self, db, claim):
        return self.row if self.row.status == "running" else None

    async def _complete(self, claim, body, result):
        save = chat_service.save_assistant_message

        async def projectable_save(**kwargs):
            row = await save(**kwargs)
            if isinstance(getattr(row, "content", None), str):
                return row
            return SimpleNamespace(
                id=row.id, content=kwargs["answer"], tool_events=kwargs["tool_events"],
                cards=kwargs["cards"], confirmation=kwargs["confirmation"],
                msg_metadata=chat_service.compact_chat_message_metadata(kwargs["extra_metadata"]),
            )

        with patch.object(chat_service, "save_assistant_message", projectable_save):
            return await super()._complete(claim, body, result)

    async def _settle(self, claim, *, status, code):
        self.row.status = status
        return claim.view.model_copy(update={"status": status, "error_code": code})


async def stream_chat_message(session_id, user_id, content, output_language, db=None):
    body = ChatMessageSendRequest(content=content, output_language=output_language)
    service = ChatTurnService(chat.AsyncSessionLocal) if db is None else InMemoryClaimService(BorrowedSessions(db))
    claim = await service.register(session_id, user_id, body)
    async with aclosing(stream_registered_turn(service, claim, body, chat.process_message)) as stream:
        async for chunk in stream:
            yield chunk
