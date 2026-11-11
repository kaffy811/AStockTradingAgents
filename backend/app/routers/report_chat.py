"""
app/routers/report_chat.py — 问财报 Chat Copilot API Router

Endpoint:
  POST /api/v1/stock/{code}/report-chat

Path param `code` formats supported:
  600519        → CN, 600519
  600519.SH     → CN, 600519
  000001.SZ     → CN, 000001
  688981.SH     → CN, 688981
  838030.BJ     → CN, 838030
  00700.HK      → HK, 00700   (graceful 200 + partial error)
  AAPL          → US, AAPL    (graceful 200 + partial error)

Only CN market is supported; HK/US return HTTP 200 with partial=True + error.

Phase 6K additions:
  - Request: force_refresh, session_id, use_memory fields
  - Response headers: X-RateLimit-Limit-Minute, X-RateLimit-Remaining-Minute,
                      X-RateLimit-Limit-Hour, X-RateLimit-Remaining-Hour
  - HTTP 429 when rate limit exceeded (with Retry-After header)
"""
from __future__ import annotations

import asyncio
import logging
import re
import hashlib
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

import uuid
from datetime import datetime, timezone

from app.core.database import get_db
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.core.error_codes import (
    REPORT_CHAT_RATE_LIMITED,
    REPORT_RAG_NOT_READY,
    INTERNAL_ERROR,
)

log = logging.getLogger(__name__)

report_chat_router = APIRouter(
    prefix="/api/v1",
    tags=["report-chat"],
)

# ── Constants ─────────────────────────────────────────────────────────────────

_DISCLAIMER_HEADER = (
    "For informational purposes only. "
    "Not investment advice. Invest at your own risk."
)

# Canonical disclaimer for report-chat context (Phase 6L)
_CANONICAL_DISCLAIMER = (
    "本内容基于已接入的公开数据和可用财报片段生成，"
    "仅供信息参考，不构成投资建议。"
)

_MAX_QUESTION_LEN = 500
_MAX_TOP_K = 10

# 当财报索引尚未建立时，引导用户执行的操作建议
_ACTION_SUGGESTIONS_NO_RAG = [
    {"action": "discover_reports", "label": "自动查找财报"},
    {"action": "build_index",      "label": "生成索引（需先下载财报）"},
]


# ── Request / Response schemas ────────────────────────────────────────────────

class ReportChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=_MAX_QUESTION_LEN)
    report_types: Optional[list[str]] = Field(
        default=None,
        description="Filter by report types, e.g. ['annual', 'semi-annual']",
    )
    years: Optional[list[int]] = Field(
        default=None,
        description="Filter by report year(s), e.g. [2022, 2023]",
    )
    report_id: Optional[int] = Field(
        default=None,
        ge=1,
        description="Explicit ReportDocument id. If invalid, the agent must not fall back to another report.",
    )
    top_k: int = Field(
        default=6,
        ge=1,
        description="Number of RAG chunks to retrieve (1–10, capped at 10)",
    )
    # Phase 6K fields
    force_refresh: bool = Field(
        default=False,
        description="Bypass Redis cache and force a fresh LLM call",
    )
    session_id: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Client session ID for conversation memory (same stock only)",
    )
    use_memory: bool = Field(
        default=True,
        description="Whether to inject previous turns from session memory into the prompt",
    )

    @field_validator("question")
    @classmethod
    def question_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("question must not be blank")
        return v[:_MAX_QUESTION_LEN]

    @field_validator("top_k")
    @classmethod
    def cap_top_k(cls, v: int) -> int:
        return min(v, _MAX_TOP_K)

    @field_validator("session_id")
    @classmethod
    def sanitize_session_id(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        # Allow only safe ASCII for Redis key safety
        import re
        if not re.match(r"^[a-zA-Z0-9_\-:\.]{1,128}$", v):
            return None
        return v


_BARE_CN_REFERENCE = re.compile(
    r"(?<![a-z0-9_.])([0-9]{6})(?![a-z0-9_]|\.[0-9]|,[0-9]{3}(?![0-9])"
    r"|\s*(?:[%％]|(?:万亿|万|亿)?(?:元|手|股(?!票|价|市|东|息|本|权))|[万亿](?![\u4e00-\u9fff])|CNY|USD|HKD))",
    re.IGNORECASE,
)


def _question_cn_references(question: str) -> set[str]:
    from unicodedata import normalize

    from app.services.report_period import REPORT_ID_REFERENCE

    text = REPORT_ID_REFERENCE.sub(" ", normalize("NFKC", question))
    return set(_BARE_CN_REFERENCE.findall(text))


# ── Code parsing ──────────────────────────────────────────────────────────────

def _parse_code(code: str) -> tuple[str, str]:
    """
    Parse a stock code string into (market, symbol).

    Supports:
      "600519"      → ("CN", "600519")
      "600519.SH"   → ("CN", "600519")
      "000001.SZ"   → ("CN", "000001")
      "838030.BJ"   → ("CN", "838030")
      "00700.HK"    → ("HK", "00700")
      "700.HK"      → ("HK", "00700")
      "AAPL"        → ("US", "AAPL")
    """
    from unicodedata import normalize

    code = normalize("NFKC", code).strip()

    if "." in code:
        parts = code.rsplit(".", 1)
        symbol_part = parts[0]
        suffix = parts[1].upper()

        if suffix in ("SH", "SZ", "BJ"):
            from app.services.security_entity_resolver import ts_code_for

            if not symbol_part.isascii() or not symbol_part.isdigit() or len(symbol_part) != 6:
                raise ValueError("invalid CN security code")
            if ts_code_for("CN", symbol_part) != f"{symbol_part}.{suffix}":
                raise ValueError("security exchange suffix mismatch")
            return "CN", symbol_part
        elif suffix == "HK":
            # Ensure 5-digit zero-padded
            digits = symbol_part.lstrip("0") or "0"
            return "HK", digits.zfill(5)
        else:
            return "US", symbol_part
    else:
        if code.isdigit():
            if len(code) == 6:
                return "CN", code
            elif len(code) <= 5:
                return "HK", code.zfill(5)
        return "US", code


def _get_client_ip(request: Request) -> str | None:
    """Use the ASGI peer; trusted proxy handling belongs to server config."""
    if request.client:
        return request.client.host
    return None


def scoped_report_session(user_id: str, session_id: str | None) -> str | None:
    """Bind opaque client sessions to the authenticated owner on the server."""
    if not session_id:
        return None
    payload = f"report-chat-v2:{user_id}:{session_id}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _disclaimer_response(
    data: dict,
    status_code: int = 200,
    extra_headers: dict | None = None,
) -> JSONResponse:
    headers = {"X-Data-Disclaimer": _DISCLAIMER_HEADER}
    if extra_headers:
        headers.update(extra_headers)
    return JSONResponse(
        content=data,
        status_code=status_code,
        headers=headers,
    )


def _rate_limit_headers(rl_result) -> dict:
    """Build rate-limit HTTP response headers from a RateLimitResult."""
    return {
        "X-RateLimit-Limit-Minute":     str(rl_result.limit_minute),
        "X-RateLimit-Remaining-Minute": str(rl_result.remaining_minute),
        "X-RateLimit-Limit-Hour":       str(rl_result.limit_hour),
        "X-RateLimit-Remaining-Hour":   str(rl_result.remaining_hour),
    }


# ── Endpoint ──────────────────────────────────────────────────────────────────

@report_chat_router.get("/stock/{code}/report-chat/status")
async def report_chat_status(
    code: str,
    db: AsyncSession = Depends(get_db),
    user: AuthPrincipal = Depends(get_current_user),
    report_id: int | None = Query(None, ge=1),
    include_reports: bool = False,
) -> JSONResponse:
    """Read index readiness for the requested or latest report without generating an answer."""
    from app.services.report_chat_status import get_report_chat_status

    try:
        market, symbol = _parse_code(code)
    except ValueError:
        return JSONResponse({"status": "unsupported"}, status_code=422)
    if market != "CN":
        return JSONResponse({"status": "unsupported"})
    try:
        async with asyncio.timeout(3):
            result = await get_report_chat_status(
                db, symbol, datetime.now(timezone.utc), report_id=report_id, include_reports=include_reports,
            )
    except Exception as exc:
        log.warning("report_chat_status_unavailable error_class=%s", type(exc).__name__)
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@report_chat_router.post(
    "/stock/{code}/report-chat",
    summary="问财报 — 基于公开财报的 Q&A",
    description=(
        "基于已接入的公开财报片段，使用 AI 回答关于指定股票的财务问题。\n\n"
        "- 仅支持 A 股（CN 市场）\n"
        "- 不提供投资建议或目标价\n"
        "- 答案仅基于已接入的财报片段，数据覆盖以系统实际接入情况为准\n"
        "- 支持 Redis 缓存（force_refresh=true 绕过缓存）\n"
        "- 支持会话记忆（传 session_id 开启同股票追问）"
    ),
    response_description="结构化问答结果，含引用片段、置信度、合规审核摘要、缓存元信息、记忆元信息",
)
async def report_chat(
    code: str,
    body: ReportChatRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: AuthPrincipal = Depends(get_current_user),
) -> JSONResponse:
    """
    POST /api/v1/stock/{code}/report-chat

    Never returns HTTP 500 — all errors are surfaced as partial=True in the JSON body.
    HTTP 429 is returned only when rate limit is exceeded.
    """
    from app.services.rate_limit_service import rate_limit_meta_dict
    from app.services.report_generation_budget import generate_report_answer

    session_id = scoped_report_session(str(user.id), body.session_id)

    request_id = uuid.uuid4().hex
    smoke_nonce = request.headers.get("X-Release-Smoke-Nonce", "")
    from app.services.report_analysis_trace_service import (
        ReportAnalysisTraceRecorder,
        final_response_audit_payload,
    )
    trace = ReportAnalysisTraceRecorder(request_id=request_id)
    await trace.initialize(
        question=body.question, session_id=session_id, market="UNPARSED", symbol=code,
        report_id=body.report_id, years=body.years,
    )
    await trace.start("S0", {
        "request_id": request_id, "question": body.question, "force_refresh": body.force_refresh,
        "report_id": body.report_id, "years": body.years, "top_k": body.top_k,
        "release_smoke_nonce": smoke_nonce if re.fullmatch(r"[a-f0-9]{32}", smoke_nonce) else None,
    })
    await trace.finish("S0", payload={"request_accepted": True})

    # ── 1. Parse stock code ───────────────────────────────────────────────────
    security_args: dict[str, str] = {}
    security_error = "SECURITY_CODE_UNCONFIRMED"
    security_message = f"无法解析股票代码 '{code}'，请使用标准格式（如 600519、600519.SH）。"
    try:
        market, symbol = _parse_code(code)
        if market == "CN":
            from app.services.security_entity_resolver import qualified_cn_codes, security_entity_resolver, ts_code_for

            bare = _question_cn_references(body.question)
            qualified = qualified_cn_codes(code) | qualified_cn_codes(body.question)
            security_conflict = bool(bare - {symbol}) or any(
                item.split(".", 1)[0] != symbol for item in qualified
            )
            if security_conflict:
                security_error = "REPORT_SECURITY_CONFLICT"
                security_message = "问题里的证券代码与当前财报页面的证券不同，请切换到对应证券或修改问题。"
                raise ValueError(security_error)
            if qualified:
                if len(qualified) != 1 or not next(iter(qualified)).startswith(f"{symbol}."):
                    raise ValueError("question and report security do not match")
                entities = await asyncio.wait_for(
                    security_entity_resolver.resolve(db, next(iter(qualified)), market_hint="CN"),
                    timeout=6.0,
                )
                matches = entities.get("entities") or []
                if entities.get("ambiguity") or len(matches) != 1 or {matches[0].ts_code} != qualified:
                    raise ValueError("security exchange could not be verified")
                security_args["ts_code"] = matches[0].ts_code
            expected_code = security_args.get("ts_code") or ts_code_for("CN", symbol)
            try:
                named_codes = await asyncio.wait_for(
                    security_entity_resolver.resolve_cn_name_mentions(db, body.question), timeout=6.0,
                )
                if named_codes is None and db is not None:
                    raise LookupError("security directory empty")
            except Exception:
                security_error = "REPORT_SECURITY_DIRECTORY_UNAVAILABLE"
                security_message = "证券名称暂时无法核验，请稍后重试。"
                raise
            if named_codes and named_codes != {expected_code}:
                security_error = "REPORT_SECURITY_CONFLICT"
                security_message = "问题中的公司名称与当前证券不一致或指向多家证券，请确认要查询的公司。"
                raise ValueError(security_error)
            if not named_codes and re.search(r"股份有限公司|有限责任公司|有限公司", body.question):
                security_error = "REPORT_SECURITY_UNCONFIRMED"
                security_message = "无法确认问题中的公司全称，请使用证券简称或完整证券代码。"
                raise ValueError(security_error)
    except Exception as e:
        log.warning("report_chat parse_error request_id=%s code=%r: %s", request_id, code, e)
        result = {
            "answer": security_message,
            "source_chunks": [],
            "review_audit": {},
            "rag_status": "unavailable",
            "confidence": "low",
            "evidence_used": [],
            "data_limitations": [security_message],
            "disclaimer": _CANONICAL_DISCLAIMER,
            "error_code": security_error,
            "errors": [security_error],
            "status": "clarification_required" if security_error in {
                "REPORT_SECURITY_CONFLICT", "REPORT_SECURITY_UNCONFIRMED",
            } else "rejected",
            "partial": True,
            "request_id": request_id,
        }
        await trace.start("S1", {"code": code})
        await trace.finish("S1", status="failed", error_code="CODE_PARSE_FAILED", payload={"error": type(e).__name__})
        await trace.start("S8", result)
        _audit_result = final_response_audit_payload(result)
        await trace.finish("S8", status="rejected", error_code=result["error_code"], output_data=_audit_result, payload={"final_status": "rejected", "final_response": _audit_result})
        await trace.finalize(result)
        return _disclaimer_response(result, status_code=503 if security_error == "REPORT_SECURITY_DIRECTORY_UNAVAILABLE" else 422)

    # ── 3. Market gate — only CN supported ───────────────────────────────────
    if market != "CN":
        market_label = {"HK": "港股", "US": "美股"}.get(market, market)
        result = {
                "answer": (
                    f"当前问财报功能仅支持 A 股（CN 市场）。"
                    f"您输入的代码 '{code}' 被识别为{market_label}，暂不支持。"
                ),
                "source_chunks": [],
                "review_audit": {},
                "rag_status": "unavailable",
                "confidence": "high",
                "evidence_used": [],
                "data_limitations": [f"不支持市场: {market}（仅支持 CN）"],
                "disclaimer": _CANONICAL_DISCLAIMER,
                "errors": [f"Unsupported market: {market}"],
                "partial": True,
        }
        await trace.start("S8", result)
        _audit_result = final_response_audit_payload(result)
        await trace.finish("S8", status="rejected", error_code="UNSUPPORTED_MARKET", output_data=_audit_result, payload={"final_response": _audit_result})
        await trace.finalize(result)
        return _disclaimer_response(result)

    # Shared cost gate and report generation.
    client_ip = _get_client_ip(request)
    rl_result, result = await generate_report_answer(
        str(user.id),
        ip=client_ip,
        market=market,
        symbol=symbol,
        question=body.question,
        db=db,
        report_types=body.report_types,
        years=body.years,
        report_id=body.report_id,
        top_k=body.top_k,
        force_refresh=body.force_refresh,
        session_id=session_id,
        use_memory=body.use_memory,
        trace_recorder=trace,
        **security_args,
    )
    rl_headers = _rate_limit_headers(rl_result)

    if not rl_result.allowed:
        limiter_unavailable = rl_result.service_unavailable
        limit_error_code = "REPORT_CHAT_RATE_LIMITER_UNAVAILABLE" if limiter_unavailable else REPORT_CHAT_RATE_LIMITED
        limit_message = "限流服务暂不可用，请稍后重试。" if limiter_unavailable else "请求过于频繁，请稍后再试。"
        log.info("report_chat rate_limited request_id=%s code=%s ip=%s", request_id, code, client_ip)
        rate_limit_body = {
            "answer": limit_message,
            "source_chunks": [],
            "review_audit": {},
            "rag_status": "unavailable",
            "confidence": "high",
            "evidence_used": [],
            "data_limitations": [limit_message],
            "disclaimer": _CANONICAL_DISCLAIMER,
            "error_code": limit_error_code,
            "errors": [limit_error_code],
            "partial": True,
            "rate_limit_meta": rate_limit_meta_dict(rl_result),
            "request_id": request_id,
        }
        extra = dict(rl_headers)
        if rl_result.retry_after_seconds:
            extra["Retry-After"] = str(rl_result.retry_after_seconds)
        await trace.start("S8", rate_limit_body)
        await trace.finish("S8", status="rejected", error_code=limit_error_code, output_data=rate_limit_body)
        await trace.finalize(rate_limit_body)
        return _disclaimer_response(rate_limit_body, status_code=503 if rl_result.service_unavailable else 429, extra_headers=extra)

    result = result or {}
    # ── 4a. Inject REPORT_RAG_NOT_READY error code when no index exists ──────
    rag_status = result.get("rag_status", "")
    source_chunks = result.get("source_chunks") or []
    if rag_status == "unavailable" and not source_chunks and "error_code" not in result:
        result["error_code"] = REPORT_RAG_NOT_READY
        result["answer"] = (
            "当前尚未接入可检索的财报索引。你可以先在'年报文件'中点击'自动查找财报'，"
            "找到年报后执行下载和索引，再进行问财报。"
        )
        result["action_suggestions"] = _ACTION_SUGGESTIONS_NO_RAG

    # Inject rate_limit_meta and request_id into every response
    result["rate_limit_meta"] = rate_limit_meta_dict(rl_result)
    result.setdefault("request_id", request_id)
    result.setdefault("disclaimer", _CANONICAL_DISCLAIMER)

    log.info(
        "report_chat completed request_id=%s code=%s rag_status=%s partial=%s cache_hit=%s",
        request_id, code,
        result.get("rag_status", "unknown"),
        result.get("partial", False),
        result.get("cache_meta", {}).get("hit", False),
    )

    await trace.start("S8", {
        "status": result.get("status"), "partial": result.get("partial"),
        "errors": result.get("errors"),
    })
    _audit_result = final_response_audit_payload(result)
    await trace.finish(
        "S8", status="rejected" if result.get("status") in {"failed", "rejected"} else "completed",
        error_code=result.get("error_code"),
        output_data=_audit_result,
        payload={"final_status": result.get("status"), "partial": bool(result.get("partial")), "final_response": _audit_result},
    )
    await trace.finalize(result)

    return _disclaimer_response(result, extra_headers=rl_headers)
