"""Serialize registered chat turns to SSE, with safe progress before commit."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import AsyncGenerator, TYPE_CHECKING

import logging

from app.agents.tool_progress import public_tool_progress
from app.agents.financial_safety_postprocessor import sanitize_financial_answer
if TYPE_CHECKING:
    from app.models.chat import ChatMessageSendRequest
    from app.services.chat_turn_service import ChatTurnService, Orchestrate, TurnClaim

log = logging.getLogger(__name__)

# ── Event types ────────────────────────────────────────────────────────────────

ETYPE_USER_SAVED          = "user_message_saved"
ETYPE_AGENT_STARTED       = "agent_started"
ETYPE_PLACEHOLDER_CREATED = "assistant_placeholder_created"
ETYPE_INTENT_DETECTED     = "intent_detected"
ETYPE_PLANNER_STARTED     = "planner_started"
ETYPE_PLANNER_STEP_START  = "planner_step_started"
ETYPE_PLANNER_STEP_DONE   = "planner_step_completed"
ETYPE_SKILL_STARTED       = "skill_started"
ETYPE_SKILL_COMPLETED     = "skill_completed"
ETYPE_TOOL_STARTED        = "tool_started"
ETYPE_TOOL_COMPLETED      = "tool_completed"
ETYPE_RAG_RETRIEVE_START  = "rag_retrieve_started"
ETYPE_RAG_RETRIEVE_DONE   = "rag_retrieve_completed"
ETYPE_RAG_REVIEW_START    = "rag_review_started"
ETYPE_RAG_REVIEW_DONE     = "rag_review_completed"
ETYPE_CONFIRM_REQUIRED    = "confirmation_required"
ETYPE_ANSWER_DELTA        = "answer_delta"
ETYPE_ANSWER_COMPLETED    = "answer_completed"
ETYPE_CARDS_DELTA         = "cards_delta"
ETYPE_MESSAGE_PERSISTED   = "message_persisted"
ETYPE_COMPLETED           = "agent_completed"
ETYPE_ERROR               = "agent_error"
ETYPE_KEEPALIVE           = "keepalive"

# Phase 1: real thinking and structured final_answer
ETYPE_THINKING            = "thinking"
ETYPE_TOOL_CALL_START     = "tool_call_start"
ETYPE_TOOL_CALL_RESULT    = "tool_call_result"
ETYPE_FINAL_ANSWER        = "final_answer"

# Phase 2E-1: Multi-Agent Orchestrator events
ETYPE_ORCHESTRATOR_START  = "orchestrator_start"
ETYPE_SUBAGENT_START      = "subagent_start"
ETYPE_SUBAGENT_RESULT     = "subagent_result"
ETYPE_RISK_REVIEW_START   = "risk_review_start"
ETYPE_RISK_REVIEW_RESULT  = "risk_review_result"
ETYPE_SYNTHESIS_START     = "synthesis_start"

def build_fallback_final_answer(reason: str = "") -> dict:
    """
    Return a safe, no-hallucination fallback final_answer payload.

    Called when SSE stream hits an exception or timeout before a real
    final_answer has been emitted.  Never invents data — only returns
    a structured error shell with the safety disclaimer.
    """
    note = f"（{reason[:120]}）" if reason else ""
    return {
        "summary":      f"本次请求未能完成，请稍后重试。{note}",
        "analysis":     "由于技术原因，本次分析未能完成。请检查网络或稍后重试。",
        "data_points":  [],
        "risk_points":  ["分析过程发生错误，结论不可信赖，请重新提问"],
        "sources":      [],
        "disclaimer":   "仅供研究参考，不构成投资建议。",
        "data_quality": {"market_data_available": False, "warnings": []},
    }


# ── ChatStreamEvent ────────────────────────────────────────────────────────────

@dataclass
class ChatStreamEvent:
    event_type: str
    sequence: int
    payload: dict = field(default_factory=dict)
    message_id: str = ""
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_sse(self) -> str:
        data = {
            "event_type": self.event_type,
            "sequence":   self.sequence,
            "message_id": self.message_id,
            "payload":    self.payload,
            "created_at": self.created_at,
        }
        return (
            f"event: {self.event_type}\n"
            f"id: {self.sequence}\n"
            f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
        )


# ── Main generator ─────────────────────────────────────────────────────────────

_KEEPALIVE_INTERVAL = 15.0   # seconds between keepalive comments
_ANSWER_CHUNK_SIZE  = 25     # chars per answer_delta chunk
_ORCHESTRATION_TIMEOUT_SECONDS = 55.0


def _record_shadow_timeout_diagnostic(*, raw_query: str, conversation_id: str, user_id: str) -> None:
    try:
        from app.agent_runtime.contracts import new_id  # noqa: PLC0415
        from app.agent_runtime.shadow_correlation import current_correlation  # noqa: PLC0415
        from app.agent_runtime.shadow_diagnostics import pi_shadow_diagnostics_sink  # noqa: PLC0415
        from app.core.config import settings  # noqa: PLC0415

        if (getattr(settings, "agent_executor_mode", "legacy") or "").strip().lower() != "pi_compatible_shadow":
            return
        correlation = current_correlation()
        pi_shadow_diagnostics_sink.record(
            raw_query=raw_query,
            conversation_id=conversation_id,
            user_id=user_id,
            correlation=correlation,
            result={
                "schema_version": "pi_financial_runtime_v1",
                "trace_id": correlation.get("request_trace_id") or new_id("trace"),
                "run_id": correlation.get("shadow_run_id") or new_id("run"),
                "status": "timeout",
                "agent_id": "official_report_pdf_pi_v1",
                "turn_count": 0,
                "tool_call_count": 0,
                "metrics": {"latency_ms": int(_ORCHESTRATION_TIMEOUT_SECONDS * 1000), "model_calls": 0, "tool_calls": 0},
                "error": {"code": "PI_SHADOW_STREAM_ORCHESTRATION_TIMEOUT"},
                "events": [],
                "findings": [],
                "evidence_ids": [],
                "shadow_input": {"conversation_id": conversation_id},
            },
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("chat_streaming: shadow timeout diagnostic failed: %s", exc)


async def stream_registered_turn(
    service: ChatTurnService, claim: TurnClaim, body: ChatMessageSendRequest, orchestrate: Orchestrate,
) -> AsyncGenerator[str, None]:
    """Adapt one shared turn to the existing SSE wire protocol."""
    from contextlib import suppress

    from anyio import CancelScope

    from app.services.chat_turn_service import ChatTurnError

    sequence = 0
    placeholder = str(claim.view.turn_id)
    queue: asyncio.Queue[tuple[str, dict]] = asyncio.Queue(maxsize=128)
    reviewed: dict = {}
    seen_tools: Counter[str] = Counter()

    def event(event_type: str, payload: dict, message_id: str = placeholder) -> str:
        nonlocal sequence
        sequence += 1
        return ChatStreamEvent(event_type, sequence, payload, message_id).to_sse()

    async def progress(event_type: str, payload: dict) -> None:
        if event_type in {ETYPE_COMPLETED, ETYPE_ERROR, ETYPE_ANSWER_DELTA, ETYPE_ANSWER_COMPLETED,
                          ETYPE_CONFIRM_REQUIRED, ETYPE_CARDS_DELTA, ETYPE_MESSAGE_PERSISTED,
                          "turn_state", "thinking"}:
            return
        if event_type == ETYPE_FINAL_ANSWER:
            reviewed.clear()
            reviewed.update(payload)
            return
        safe = public_tool_progress(event_type, payload)
        if event_type == ETYPE_TOOL_COMPLETED:
            source = safe.get("tool_event", safe)
            seen_tools[source.get("name") or source.get("tool_name") or ""] += 1
        await queue.put((event_type, safe))

    task = asyncio.create_task(service.execute(claim, body, orchestrate, progress))
    pending_progress: asyncio.Task | None = None
    try:
        yield event("turn_state", claim.view.model_dump(mode="json", exclude={"result"}))
        if claim.view.message_id:
            yield event(ETYPE_USER_SAVED, {"message_id": str(claim.view.message_id)})
        if claim.title:
            yield event("session_title_updated", {"session_id": str(claim.session_id), "title": claim.title})
        if claim.acquired:
            yield event(ETYPE_AGENT_STARTED, {"session_id": str(claim.session_id)})
            yield event(ETYPE_PLACEHOLDER_CREATED, {"message_id": placeholder})
        while not task.done() or not queue.empty():
            pending_progress = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({task, pending_progress}, timeout=_KEEPALIVE_INTERVAL, return_when=asyncio.FIRST_COMPLETED)
            if pending_progress in done:
                event_type, payload = pending_progress.result()
                pending_progress = None
                try:
                    frame = event(event_type, payload)
                except (TypeError, ValueError):
                    log.debug("chat_turn_dropped_non_json_progress turn_id=%s event=%s", claim.view.turn_id, event_type)
                    continue
                yield frame
            else:
                pending_progress.cancel()
                with suppress(asyncio.CancelledError):
                    await pending_progress
                pending_progress = None
                if not done:
                    yield ": keepalive\n\n"

        try:
            view = task.result()
        except ChatTurnError as exc:
            yield event(ETYPE_ERROR, {"error_code": exc.code, "error": "会话或轮次当前不可用。"})
            yield event(ETYPE_COMPLETED, {"status": "failed", "error_code": exc.code, "answer_length": 0})
            yield ": stream-end\n\n"
            return
        except Exception as exc:
            log.warning("chat_turn_stream_status_unavailable turn_id=%s error_class=%s", claim.view.turn_id, type(exc).__name__)
            return  # EOF is uncertain. Clients query the durable result.
        yield event("turn_state", view.model_dump(mode="json", exclude={"result"}))
        result = view.result
        if result is None:
            if view.status != "running":
                yield event(ETYPE_ERROR, {"error_code": view.error_code, "error": build_fallback_final_answer()["summary"]})
                yield event(ETYPE_COMPLETED, {"status": view.status, "error_code": view.error_code, "answer_length": 0})
            yield ": stream-end\n\n"
            return
        metadata = result.metadata or {}
        for tool in result.tool_events:
            name = tool["name"]
            if seen_tools[name]:
                seen_tools[name] -= 1
            elif name not in {"rag_retrieve", "rag_review", "get_recent_reports_tool", "get_report_detail_tool"}:
                yield event(ETYPE_TOOL_COMPLETED, {"tool_event": tool})
        if result.confirmation:
            yield event(ETYPE_CONFIRM_REQUIRED, {"confirmation": result.confirmation})
        if result.cards:
            yield event(ETYPE_CARDS_DELTA, {"cards": result.cards})
        answer = result.answer
        for offset in range(0, len(answer), _ANSWER_CHUNK_SIZE):
            yield event(ETYPE_ANSWER_DELTA, {"delta": answer[offset:offset + _ANSWER_CHUNK_SIZE]})
        if reviewed:
            payload = sanitize_financial_answer(reviewed) if reviewed.get("full_text") == answer else {"full_text": answer}
            yield event(ETYPE_FINAL_ANSWER, payload)
        outcome = {"status": result.status, "error_code": metadata.get("error_code"), "answer_length": len(answer)}
        if answer or not result.confirmation:
            yield event(ETYPE_ANSWER_COMPLETED, {**outcome, "answer": answer, "final_answer": answer})
        mid = str(result.assistant_message_id)
        persisted = {**outcome, "message_id": mid, "assistant_message_id": mid}
        yield event(ETYPE_MESSAGE_PERSISTED, persisted, mid)
        yield event(ETYPE_COMPLETED, {
            **persisted, "has_confirmation": bool(result.confirmation), "has_cards": bool(result.cards),
            "clarification": metadata.get("clarification"), "response_kind": metadata.get("response_kind"),
            "metadata": metadata,
        }, mid)
        yield ": stream-end\n\n"
    finally:
        with CancelScope(shield=True):
            if pending_progress is not None:
                pending_progress.cancel()
                await asyncio.gather(pending_progress, return_exceptions=True)
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                await service.interrupt(claim)
            else:
                await asyncio.gather(task, return_exceptions=True)
