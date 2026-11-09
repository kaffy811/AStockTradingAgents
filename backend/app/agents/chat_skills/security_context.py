"""Resolve a single validated research subject before any data tool is called."""
from __future__ import annotations

import logging
import re
from typing import Any, Literal

from pydantic import BaseModel, ValidationError, model_validator

from app.agents.chat_skills.base import SkillContext, _extract_stock_hint
from app.agents.chat_tools.tool_result import ToolResult
from app.services.security_entity_resolver import ts_code_for

log = logging.getLogger(__name__)


class ResearchSecurity(BaseModel):
    market: Literal["CN", "HK", "US"]
    symbol: str
    name: str
    ts_code: str = ""

    @model_validator(mode="after")
    def validate_identifier(self) -> ResearchSecurity:
        patterns = {"CN": r"\d{6}", "HK": r"\d{5}", "US": r"[A-Z]{1,5}(?:[.-][A-Z])?"}
        if not re.fullmatch(patterns[self.market], self.symbol):
            raise ValueError("invalid security identifier")
        expected = ts_code_for(self.market, self.symbol)
        if self.ts_code and self.ts_code != expected:
            raise ValueError("security exchange suffix mismatch")
        self.ts_code = expected
        return self


async def resolve_research_security(message: str, context: SkillContext) -> ToolResult:
    """Use current-turn canonical context, or the resolver, and fail closed.

    The user and all resolver outputs are untrusted until schema/consistency
    checks pass. A missing or ambiguous security never becomes a sample ticker.
    """
    failure = ToolResult(
        ok=False, tool_name="resolve_stock_tool",
        summary="无法唯一确认研究标的，请补充公司名称、代码和市场。",
        error="SECURITY_CLARIFICATION_REQUIRED",
    )
    metadata = context.metadata or {}
    if metadata.get("ambiguity"):
        return failure
    hint = _extract_stock_hint(message)
    primary = metadata.get("primary_entity")
    candidate: dict[str, Any]
    try:
        if isinstance(primary, dict) and primary.get("symbol"):
            candidate = primary
        else:
            result = await context.tool_registry.call(
                "resolve_stock_tool", context.db,
                event_callback=context.event_callback,
                query=hint.get("query") or message,
                market=hint.get("market", "CN"),
            )
            if not result.ok or not isinstance(result.data, dict):
                return failure
            candidate = result.data
        security = ResearchSecurity(
            market=str(candidate.get("market") or "CN").upper(),
            symbol=str(candidate.get("symbol") or ""),
            name=str(candidate.get("name") or candidate.get("short_name") or candidate.get("symbol") or ""),
            ts_code=str(candidate.get("ts_code") or ""),
        )
        if hint.get("symbol") and (
            hint["symbol"] != security.symbol or hint.get("market") != security.market
        ):
            log.warning("research_security_current_turn_conflict")
            return failure
        if hint.get("query", "").upper().endswith((".SH", ".SZ", ".BJ")):
            if hint["query"].upper() != security.ts_code:
                return failure
        return ToolResult(
            ok=True, tool_name="resolve_stock_tool", summary=f"{security.market}/{security.symbol} → {security.name}",
            data=security.model_dump(), source="validated_security_context",
        )
    except (ValidationError, ValueError, TypeError):
        log.warning("research_security_validation_failed")
        return failure
    except Exception:
        log.exception("research_security_resolution_failed")
        return failure
