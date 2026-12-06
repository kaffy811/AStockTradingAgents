"""
Chat Router — Phase C9 Skill Discovery.

路由：
  POST   /chat/sessions                               创建 session
  GET    /chat/sessions                               列出当前用户 sessions
  GET    /chat/sessions/{session_id}                  获取 session 详情（含 messages）
  POST   /chat/sessions/{session_id}/messages         发送消息（real tool orchestrator）
  POST   /chat/sessions/{session_id}/confirm          确认 / 取消 pending action
  DELETE /chat/sessions/{session_id}                  软删除 session
  GET    /chat/sessions/{session_id}/memory           获取 session 结构化记忆（C8）
  POST   /chat/sessions/{session_id}/memory/clear     清空 session 记忆（不删消息）（C8）
  GET    /chat/skills                                 列出可用 Agent 技能（C9）

所有接口需要 Bearer token 鉴权。
user_id 严格从 JWT 读取，不接受请求体传入。
用户只能访问自己的 session（返回 404 而非 403 避免枚举）。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import aclosing
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.chat_confirmation import is_expired
from app.agents.chat_orchestrator import get_skills_list, process_confirm, process_message
import app.agents.chat_memory as _mem
from app.core.database import AsyncSessionLocal, get_db
from app.dependencies import get_current_user
from app.models.chat import (
    ChatConfirmRequest,
    ChatConfirmResponse,
    ChatMessageSendRequest,
    ChatMessageSendResponse,
    ChatSessionCreateRequest,
    ChatSessionCreateResponse,
    ChatSessionDetailResponse,
    ChatSessionListResponse,
    ChatSessionSearchResponse,
    ChatTurnView,
)
from app.models.user import User
from app.services import chat_service
from app.services.chat_turn_service import ChatTurnError, ChatTurnService, TurnClaim

log = logging.getLogger(__name__)

router = APIRouter(prefix="/chat", tags=["chat"])


@router.get("/data-readiness")
async def data_readiness(
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    from app.services.chat_data_readiness import chat_data_readiness

    return JSONResponse(await chat_data_readiness(db), headers={"Cache-Control": "private, no-store"})


@router.get("/suggestions")
async def chat_suggestions(
    language: str = Query("zh-CN"), offset: int = Query(0, ge=0, le=10000),
    user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> JSONResponse:
    from app.services.chat_suggestions import get_chat_suggestions

    try:
        async with asyncio.timeout(6):
            result = await get_chat_suggestions(db, user.id, english=language == "en-US", offset=offset)
    except Exception:
        log.warning("chat_suggestions_unavailable", exc_info=True)
        return JSONResponse({"items": [], "status": "unavailable"}, status_code=503)
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


# ── POST /chat/sessions ────────────────────────────────────────────────────────

@router.post(
    "/sessions",
    response_model=ChatSessionCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建新的 Chat Session",
)
async def create_chat_session(
    body: ChatSessionCreateRequest,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> ChatSessionCreateResponse:
    return await chat_service.create_session(db, user.id, body.title)


# ── GET /chat/sessions ─────────────────────────────────────────────────────────

@router.get(
    "/sessions",
    response_model=ChatSessionListResponse,
    summary="列出当前用户的 Chat Sessions",
)
async def list_chat_sessions(
    limit:  int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> ChatSessionListResponse:
    items, total = await chat_service.list_sessions(db, user.id, limit, offset)
    return ChatSessionListResponse(items=items, total=total)


# ── GET /chat/sessions/search ─────────────────────────────────────────────────
# NOTE: this route MUST be declared before /{session_id} so FastAPI doesn't
# treat "search" as a session UUID.

@router.get(
    "/sessions/search",
    response_model=ChatSessionSearchResponse,
    summary="C32.4: 搜索 Chat Sessions（关键词 + 时间筛选）",
)
async def search_chat_sessions(
    q:           str | None       = Query(default=None, max_length=200, description="关键词"),
    date_ranges: list[str] | None = Query(default=None, description="today/yesterday/7days/30days/month"),
    start_date:  datetime | None  = Query(default=None, description="自定义起始时间 (ISO)"),
    end_date:    datetime | None  = Query(default=None, description="自定义结束时间 (ISO)"),
    limit:  int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> ChatSessionSearchResponse:
    # Validate date_ranges values
    _VALID_RANGES = {"today", "yesterday", "7days", "30days", "month"}
    if date_ranges:
        invalid = [r for r in date_ranges if r not in _VALID_RANGES]
        if invalid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"无效的 date_ranges 值：{invalid}。支持：{sorted(_VALID_RANGES)}",
            )
    items, total = await chat_service.search_sessions(
        db,
        user.id,
        q           = q,
        date_from   = start_date,
        date_to     = end_date,
        date_ranges = date_ranges,
        limit       = limit,
        offset      = offset,
    )
    return ChatSessionSearchResponse(items=items, total=total)


# ── GET /chat/sessions/{session_id} ───────────────────────────────────────────

@router.get(
    "/sessions/{session_id}",
    response_model=ChatSessionDetailResponse,
    summary="获取 Session 详情（含历史消息）",
)
async def get_chat_session(
    session_id: uuid.UUID,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> ChatSessionDetailResponse:
    try:
        session, messages = await chat_service.get_session_with_messages(db, session_id, user.id)
    except ValueError as exc:
        if str(exc) != "CHAT_EVIDENCE_INTEGRITY_FAILURE":
            raise
        log.error("chat_session_evidence_integrity_failure session_id=%s", session_id)
        raise HTTPException(503, detail="CHAT_EVIDENCE_INTEGRITY_FAILURE") from None
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"session '{session_id}' not found",
        )
    return ChatSessionDetailResponse(
        session_id=session.id,
        title=session.title,
        status=session.status,
        messages=messages,
    )


@router.get("/sessions/{session_id}/messages/{message_id}/evidence")
async def get_chat_message_evidence(
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    from app.services.chat_evidence import replay_evidence

    try:
        evidence = await replay_evidence(db, session_id, message_id, user.id)
    except ValueError:
        log.error("chat_evidence_integrity_failure message_id=%s", message_id)
        raise HTTPException(status_code=503, detail="CHAT_EVIDENCE_INTEGRITY_FAILURE") from None
    if evidence is None:
        raise HTTPException(status_code=404, detail="CHAT_EVIDENCE_NOT_FOUND")
    response.headers["Cache-Control"] = "no-store"
    return evidence


# ── Chat turn lifecycle ─────────────────────────────────────────────────────────

async def _register_turn(
    service: ChatTurnService, session_id: uuid.UUID, user_id: uuid.UUID,
    body: ChatMessageSendRequest, request: Request | None,
) -> TurnClaim:
    from app.agent_runtime.shadow_correlation import SHADOW_CORRELATION_HEADER, set_correlation_from_header

    set_correlation_from_header(request.headers.get(SHADOW_CORRELATION_HEADER) if request is not None else None)
    try:
        return await service.register(session_id, user_id, body)
    except ChatTurnError as exc:
        raise HTTPException(exc.status, detail=exc.code) from None
    except (TimeoutError, SQLAlchemyError, OSError) as exc:
        log.warning("chat_turn_registration_unavailable session_id=%s error_class=%s", session_id, type(exc).__name__)
        raise HTTPException(503, detail="CHAT_TURN_REGISTRATION_UNAVAILABLE") from None


@router.get("/sessions/{session_id}/turns/{client_turn_id}", response_model=ChatTurnView)
async def get_chat_turn(
    session_id: uuid.UUID, client_turn_id: uuid.UUID, response: Response,
    user: User = Depends(get_current_user),
) -> ChatTurnView:
    try:
        view = await ChatTurnService(AsyncSessionLocal).read(session_id, user.id, client_turn_id)
    except ChatTurnError as exc:
        raise HTTPException(exc.status, detail=exc.code, headers={"Cache-Control": "no-store"}) from None
    except (TimeoutError, SQLAlchemyError, OSError):
        raise HTTPException(503, detail="CHAT_TURN_STATUS_UNAVAILABLE", headers={"Cache-Control": "no-store"}) from None
    response.headers["Cache-Control"] = "no-store"
    return view


@router.post(
    "/sessions/{session_id}/messages",
    response_model=ChatMessageSendResponse,
    responses={202: {"model": ChatTurnView}},
)
async def send_chat_message(
    session_id: uuid.UUID, body: ChatMessageSendRequest, request: Request = None,
    user: User = Depends(get_current_user),
) -> ChatMessageSendResponse | JSONResponse:
    service = ChatTurnService(AsyncSessionLocal)
    claim = await _register_turn(service, session_id, user.id, body, request)
    try:
        view = await service.execute(claim, body, process_message)
    except ChatTurnError as exc:
        raise HTTPException(exc.status, detail=exc.code) from None
    except (TimeoutError, SQLAlchemyError, OSError):
        raise HTTPException(503, detail="CHAT_TURN_STATUS_UNAVAILABLE") from None
    if view.result is not None:
        return view.result
    status_code = 202 if view.status == "running" else {
        "CHAT_REQUEST_TIMEOUT": 504, "CHAT_CONTEXT_CHANGED_RETRY": 409,
        "CHAT_TURN_EXECUTION_FAILED": 503,
    }.get(view.error_code, 409)
    return JSONResponse(view.model_dump(mode="json"), status_code=status_code, headers={"Cache-Control": "no-store"})


@router.post("/sessions/{session_id}/messages/stream")
async def send_chat_message_stream(
    session_id: uuid.UUID, body: ChatMessageSendRequest, request: Request,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    from app.agents.chat_streaming import stream_registered_turn

    service = ChatTurnService(AsyncSessionLocal)
    claim = await _register_turn(service, session_id, user.id, body, request)

    async def event_generator():
        async with aclosing(stream_registered_turn(service, claim, body, process_message)) as events:
            async for chunk in events:
                if await request.is_disconnected():
                    break
                yield chunk

    return StreamingResponse(
        event_generator(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


# ── POST /chat/sessions/{session_id}/confirm ───────────────────────────────────

@router.post(
    "/sessions/{session_id}/confirm",
    response_model=ChatConfirmResponse,
    summary="确认或取消 Pending Action（C5 Real Execution）",
)
async def confirm_chat_action(
    session_id: uuid.UUID,
    body: ChatConfirmRequest,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> ChatConfirmResponse:
    # Verify session belongs to user
    session = await chat_service.get_session(db, session_id, user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"session '{session_id}' not found",
        )

    # Find the assistant message with the matching confirmation
    pending_msg = await chat_service.find_pending_confirmation(
        db, session_id, user.id, body.confirmation_id
    )
    if pending_msg is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"confirmation '{body.confirmation_id}' not found in session",
        )

    conf = pending_msg.confirmation or {}

    # Guard: reject non-pending confirmations (idempotency)
    if conf.get("status") != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"confirmation '{body.confirmation_id}' already processed (status={conf.get('status')})",
        )

    # Guard: reject expired confirmations
    if is_expired(conf):
        await chat_service.update_confirmation_status(
            db, pending_msg.id, "expired",
            extra={"error": "操作已超时，请重新发起请求。"},
        )
        await db.commit()
        return ChatConfirmResponse(
            status="expired",
            answer="",
            tool_events=[],
            cards=[],
        )

    if not body.confirmed:
        # User cancelled — mark as cancelled in DB
        await chat_service.update_confirmation_status(
            db, pending_msg.id, "cancelled",
        )
        await db.commit()
        return ChatConfirmResponse(
            status="cancelled",
            answer="",
            tool_events=[],
            cards=[],
        )

    # Mark as confirmed + executing
    now_iso = datetime.now(timezone.utc).isoformat()
    await chat_service.update_confirmation_status(
        db, pending_msg.id, "executing",
        extra={"confirmed_at": now_iso},
    )
    await db.flush()

    # Resolve output_language from originating message metadata
    output_language = (pending_msg.msg_metadata or {}).get("output_language", "zh-CN")

    # Execute real action
    result = await process_confirm(
        confirmation_type=conf.get("type", ""),
        params=conf.get("params", {}),
        db=db,
        user_id=user.id,
        output_language=output_language,
    )

    # Mark confirmation as executed or failed
    executed_iso = datetime.now(timezone.utc).isoformat()
    await chat_service.update_confirmation_status(
        db, pending_msg.id, "executed" if result.ok else "failed",
        extra={"executed_at": executed_iso},
    )

    # Save follow-up assistant message
    await chat_service.save_assistant_message(
        db=db,
        session_id=session_id,
        user_id=user.id,
        answer=result.answer,
        tool_events=result.tool_events,
        cards=result.cards,
        confirmation=None,
        output_language=output_language,
    )
    await chat_service.update_session_last_message(db, session_id)
    await db.commit()

    return ChatConfirmResponse(
        status="confirmed" if result.ok else "failed",
        answer=result.answer,
        tool_events=result.tool_events,
        cards=result.cards,
    )


# ── DELETE /chat/sessions/{session_id} ────────────────────────────────────────

@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="软删除 Session",
)
async def delete_chat_session(
    session_id: uuid.UUID,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> None:
    found = await chat_service.soft_delete_session(db, session_id, user.id)
    if not found:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"session '{session_id}' not found",
        )


# ── GET /chat/sessions/{session_id}/memory ────────────────────────────────────

@router.get(
    "/sessions/{session_id}/memory",
    summary="获取 Session 结构化记忆（C8）",
)
async def get_session_memory(
    session_id: uuid.UUID,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> dict:
    """
    Return the structured memory for a chat session.
    Only accessible by the session owner.
    Used for debugging, demo, and frontend context panel.
    """
    session = await chat_service.get_session(db, session_id, user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"session '{session_id}' not found",
        )
    memory = await _mem.get_memory(db, session_id, user.id)
    return {"session_id": str(session_id), "memory": memory}


# ── POST /chat/sessions/{session_id}/memory/clear ─────────────────────────────

@router.post(
    "/sessions/{session_id}/memory/clear",
    status_code=status.HTTP_200_OK,
    summary="清空 Session 记忆（不删消息）（C8）",
)
async def clear_session_memory(
    session_id: uuid.UUID,
    user: User         = Depends(get_current_user),
    db:   AsyncSession = Depends(get_db),
) -> dict:
    """
    Reset the structured memory of a session to empty.
    Messages are preserved. Only the memory_v1 key in session_metadata is cleared.
    """
    session = await chat_service.get_session(db, session_id, user.id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"session '{session_id}' not found",
        )
    cleared = await _mem.clear_memory(db, session_id, user.id)
    return {"session_id": str(session_id), "cleared": cleared}


# ── GET /chat/skills ──────────────────────────────────────────────────────────

@router.get(
    "/skills",
    status_code=status.HTTP_200_OK,
    summary="列出当前 Agent 可用技能（C9 Skill Discovery）",
)
async def list_chat_skills(
    user: User = Depends(get_current_user),
) -> dict:
    """
    Return the list of registered financial research skills and their spec metadata.

    - Requires auth (Bearer token).
    - Returns only public metadata: name, display_name, description, enabled, available,
      required_tools, safety_rules.
    - Does NOT expose internal prompts or implementation details.
    - Frontend uses this for the ChatContextPanel "Agent Skills" section.
    """
    items = get_skills_list()
    return {"items": items}
