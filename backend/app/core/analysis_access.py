"""Public availability and a fail-closed gate for legacy AI analysis creation.

This inspects configuration only. It never initializes an SDK, reads business
records, consumes a quota reservation or sends a provider request.
"""
from __future__ import annotations

from typing import TypedDict

from app.core.config import settings


class AnalysisAvailability(TypedDict):
    enabled: bool
    reason_code: str | None
    message: str
    retryable: bool


def analysis_availability() -> AnalysisAvailability:
    if not settings.ai_enabled and not settings.stock_analysis_enabled:
        return {
            "enabled": False,
            "reason_code": "ANALYSIS_GENERATION_DISABLED",
            "message": "AI 个股分析当前暂停，暂不生成分析报告。可继续查看个股行情、公开消息和已有报告，或使用基础问答。",
            "retryable": False,
        }
    key = settings.stock_analysis_gemini_api_key if settings.stock_analysis_enabled else {
        "gemini": settings.gemini_api_key,
        "deepseek": settings.deepseek_api_key,
    }.get(settings.llm_provider.lower())
    if not isinstance(key, str) or not key.strip():
        return {
            "enabled": False,
            "reason_code": "ANALYSIS_MODEL_UNAVAILABLE",
            "message": "AI 个股分析暂不可用，暂不接受新的生成请求。可继续查看个股行情、公开消息和已有报告。",
            "retryable": False,
        }
    return {"enabled": True, "reason_code": None, "message": "", "retryable": True}
