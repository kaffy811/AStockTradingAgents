"""
Chat Orchestrator — Phase C9.

C4: Real read-only tools for data queries.
C5: Real action tools (add_watchlist, create_analysis_run, create_compare)
    executed after user confirmation. ConfirmationManager tracks lifecycle.
C6: Financial Skills Layer — SkillRegistry intercepts intent before C4 fallbacks.
C7: Controlled Planner — compound multi-step research task orchestration.
    RuleBasedPlanner detects compound tasks; PlannerExecutor runs them.
C8: Memory + Audit — structured session memory, ToolResult audit fields.
C9: OpenClaw-style Skill Registry — SkillSpec JSON files, skill discovery API.

Intent classification → tool calls → answer synthesis.

Financial safety rules: no 买入/卖出/持有/目标价 language in any output.
All answers carry _DISCLAIMER.
"""
from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.agents.chat_confirmation import make_confirmation
from app.agents.bilingual_query import routing_query
from app.agents.chat_tools.action_tools import (
    ActionResult,
    execute_add_to_watchlist,
    execute_create_analysis_run,
    execute_create_compare_selection,
)
from app.agents.chat_tools.industry_tools import GetIndustryHotTool, GetIndustryNewsTool, GetIndustryStocksTool, GetIndustryMarketTool
from app.agents.chat_tools.market_news_tool import GetMarketNewsTool
from app.agents.chat_tools.realtime_search_tools import SearchRealtimeNewsTool, UniversalMarketSearchTool
from app.agents.chat_tools.registry import ToolRegistry
from app.agents.chat_tools.report_tools import GetRecentReportsTool, GetReportDetailTool
from app.agents.chat_tools.stock_tools import (
    GetKlineSummaryTool,
    GetLatestNewsTool,
    GetQuoteTool,
    ResolveStockTool,
)
from app.agents.chat_tools.tool_result import ToolResult
from app.agents.chat_tools.watchlist_tools import GetWatchlistTool
from app.agents.chat_skills.base import SkillContext
from app.agents.chat_skills.registry import SkillRegistry
from app.agents.chat_skills.stock_anomaly_skill import StockAnomalySkill
from app.agents.chat_skills.risk_first_skill import RiskFirstSkill
from app.agents.chat_skills.news_catalyst_skill import NewsCatalystSkill
from app.agents.chat_skills.watchlist_review_skill import WatchlistReviewSkill
from app.agents.chat_skills.industry_hotspot_skill import IndustryHotspotSkill
from app.agents.chat_skills.report_explanation_skill import ReportExplanationSkill
from app.agents.chat_skills.general_financial_answer_skill import GeneralFinancialAnswerSkill
from app.agents.chat_planner.rule_based_planner import RuleBasedPlanner
from app.agents.chat_planner.executor import PlannerExecutor
from app.agents.intent_decision_agent import classify_intent
from app.services.market_data_provenance import format_quote_snapshot
from app.services.research_availability import (
    HISTORICAL_UNAVAILABLE, HISTORICAL_UNAVAILABLE_TEXT, is_market_time_followup,
    requests_historical_decision,
)
from app.services.security_entity_resolver import qualified_cn_codes, security_entity_resolver, ts_code_for
from app.services.official_report_entity_hints import unambiguous_official_report_entity_hint
from app.services.official_company_event_service import official_company_event_service
from app.services.tushare_eod_gateway import tushare_eod_gateway
from app.services.stock_eod_numeric_validation import (
    claim_from_evidence,
    validate_stock_eod_numeric_claims,
)
from app.services.stock_eod_display import project_stock_eod_display
import app.agents.chat_memory as _mem


log = logging.getLogger(__name__)

_DISCLAIMER = "\n\n_仅供研究参考，不构成投资建议。_"
_EMPTY_FINAL_ANSWER_TEXT = "报告数据已获取，但本次回答生成失败，请重新尝试。"
_CHAT_ENTITY_PIPELINE_VERSION = "d6_4"
_OFFICIAL_REPORT_PDF_SHADOW_PATTERN = re.compile(
    r"pdf|PDF|官方.{0,6}(链接|原文|PDF|pdf)|年报|年度报告|中报|半年报|季报|一季报|三季报|这份报告|那份报告|报告原文|报告.*在哪"
    r"|报告.*哪一份|哪一份.*报告",  # R1.1-B: "最新报告是哪一份" locator pattern
    re.IGNORECASE,
)
# R1.1-B: Analysis-intent override — prevents analysis queries that mention "年报" etc.
# from being hijacked by the PDF early-return path.
# When a query matches both the PDF pattern AND this pattern, it is routed to SkillRegistry
# (ReportExplanationSkill) instead of _handle_official_report_pdf_direct.
# Example: "分析茅台最新年报的盈利能力" → has "年报" (PDF pattern) + "分析/盈利能力" (here)
#          → SkillRegistry (analysis intent wins).
_PDF_ANALYSIS_OVERRIDE_RE = re.compile(
    r"分析|如何|怎么样|表现|情况|盈利能力|净利|毛利|增长|同比|业绩|解读|研究|评价|走势|趋势",
    re.IGNORECASE,
)
_LATEST_REPORT_SETUP_PATTERN = re.compile(
    r"(最新|最近|当前|这份|那份).{0,8}(财报|报告|定期报告).{0,12}(表现|情况|如何|怎么样|解读|分析)"
    r"|(.{0,8}(财报|报告|定期报告).{0,8}(表现|情况|如何|怎么样))",
    re.IGNORECASE,
)

_OFFICIAL_EVENT_TERMS_RE = re.compile(
    r"公告|官方披露|披露事件|"
    r"(?:年报|年度报告|半年报|半年度报告|季报|季度报告|财报).{0,12}(?:披露|重点|官方)|"
    r"(?:披露|官方).{0,12}(?:年报|年度报告|半年报|半年度报告|季报|季度报告|财报)|"
    r"分红|派息|回购|增持|减持|股东变动|权益变动|并购|重组|管理层变动|监管公告|诉讼公告|风险公告"
)
_OFFICIAL_REPORT_ANALYSIS_RE = re.compile(
    r"年报|年度报告|半年报|半年度报告|季报|季度报告|财报|业绩"
)
_EXPLICIT_REPORT_PDF_RE = re.compile(
    r"(?:年报|半年报|季报|报告|财报).{0,12}(?:pdf|原文|链接)"
    r"|(?:pdf|原文|链接).{0,12}(?:年报|半年报|季报|报告|财报)",
    re.IGNORECASE,
)
_UNAPPROVED_NEWS_SCOPE_RE = re.compile(
    r"行业.{0,16}(新闻|资讯|消息|动态)|"
    r"(新闻|资讯|消息|动态).{0,16}(行业|板块)|"
    r"市场.{0,12}(热点|新闻|资讯|消息)|"
    r"(热点|新闻|资讯|消息).{0,12}市场|"
    r"产业链|供应链|直接受益|受益.{0,8}(公司|股票)|带动.{0,10}(公司|股票)|"
    r"AI\s*热潮|新能源.{0,8}(重要新闻|行业新闻)"
)
_UNAPPROVED_THEME_SCOPE_RE = re.compile(
    r"(?:行业|主题|概念|板块|产业链|供应链).{0,16}(?:问题|影响|新闻|资讯|消息|动态|"
    r"公司|股票|上市公司|标的|机会|有哪些|是什么)|"
    r"(?:哪些|什么|相关|受益|影响).{0,12}(?:行业|主题|概念|板块|产业链|供应链|上市公司)|"
    r"(?:AI|人工智能|半导体设备|算力|机器人|新能源).{0,12}(?:主题|概念|产业链|受益公司|"
    r"相关公司|上市公司|行业消息|行业新闻)"
)
_STOCK_EOD_RESEARCH_RE = re.compile(
    r"公司资料|公司概况|基本资料|EOD|eod|"
    r"近期情况|最近情况|近期表现|最近表现|近期估值|最近估值|"
    r"财务指标|ROE|roe|盘后|收盘价|收盘|交易日|行情|估值与财务|"
    r"(?<![A-Za-z])(?:P\s*/?\s*E|P\s*/?\s*B)(?![A-Za-z])",
    re.IGNORECASE,
)
_EXPLICIT_CN_SECURITY_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:CN\s*/\s*)?(?P<symbol>\d{6})(?:\.(?:SH|SZ|BJ))?(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_REQUESTED_OFFICIAL_EVENT_TYPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("分红", re.compile(r"分红|派息|利润分配|权益分派")),
    ("回购", re.compile(r"回购")),
    ("股东增减持", re.compile(r"增持|减持|股东变动|权益变动")),
    ("并购重组", re.compile(r"并购|重组")),
    ("治理与管理层", re.compile(r"治理|管理层|董事|监事|高管")),
    ("业务进展", re.compile(r"业务进展|项目|合同|中标|投产")),
    ("监管/诉讼/风险", re.compile(r"监管|诉讼|仲裁|风险|处罚|立案")),
)
# ── Build registry ─────────────────────────────────────────────────────────────

def _build_registry() -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(GetIndustryMarketTool())
    reg.register(GetMarketNewsTool())
    for tool in [
        ResolveStockTool(),
        GetQuoteTool(),
        GetKlineSummaryTool(),
        GetLatestNewsTool(),
        GetRecentReportsTool(),
        GetReportDetailTool(),
        GetWatchlistTool(),
        GetIndustryHotTool(),
        GetIndustryStocksTool(),
        GetIndustryNewsTool(),
        SearchRealtimeNewsTool(),
        UniversalMarketSearchTool(),
    ]:
        reg.register(tool)
    return reg

_registry = _build_registry()


# ── Build skill registry ────────────────────────────────────────────────────────

def _build_skill_registry() -> SkillRegistry:
    sreg = SkillRegistry()
    for skill in [
        ReportExplanationSkill(),          # priority=10 (highest — specific intent)
        WatchlistReviewSkill(),            # priority=20
        IndustryHotspotSkill(),            # priority=30
        RiskFirstSkill(),                  # priority=35
        StockAnomalySkill(),               # priority=40
        NewsCatalystSkill(),               # priority=45
        GeneralFinancialAnswerSkill(),     # priority=100 (lowest — RAG+DeepSeek catchall)
    ]:
        sreg.register(skill)
    return sreg

_skill_registry = _build_skill_registry()


# ── Build planner + executor (C7) ─────────────────────────────────────────────

_planner  = RuleBasedPlanner()
_executor = PlannerExecutor(_skill_registry)


# ── C9 Skill discovery ─────────────────────────────────────────────────────────

def get_skills_list() -> list[dict]:
    """
    Return public skill spec metadata for the skill discovery API.
    Used by GET /chat/skills. Does NOT expose internal prompts.
    """
    from app.core.report_qa_access import report_qa_enabled
    specs = _skill_registry.list_skill_specs()
    return specs if report_qa_enabled() else [spec for spec in specs if spec.get("name") not in {"report_explanation", "report_explanation_skill", "report_comparison_skill"}]


# ── Return types (same as C3 for router compatibility) ─────────────────────────

@dataclass
class OrchestratorResult:
    answer: str
    tool_events: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    confirmation: dict | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class ConfirmResult:
    answer: str
    tool_events: list = field(default_factory=list)
    cards: list = field(default_factory=list)
    ok: bool = True
    error: str | None = None


# ── Helpers ────────────────────────────────────────────────────────────────────

def _tool_event(name: str, detail: str, status: str = "success") -> dict:
    return {"name": name, "status": status, "detail": detail}


def _card(card_type: str, data: dict) -> dict:
    return {"type": card_type, "data": data}


def _result_tool_event(r: ToolResult) -> dict:
    """Build a C8-compliant audit tool event from a ToolResult.
    Backward-compatible: always includes name/status/detail for ChatToolTrace.
    """
    event = _tool_event(r.tool_name, r.summary, "success" if r.ok else "error")
    # C8 audit fields (additive — frontend ignores unknown keys)
    event["event_type"]       = "tool_completed"
    event["permission_level"] = r.permission_level
    event["ok"]               = r.ok
    if r.duration_ms is not None:
        event["duration_ms"] = r.duration_ms
    if r.started_at is not None:
        event["started_at"] = r.started_at
    if r.error is not None:
        event["error"] = r.error
    return event


# ── Intent matchers ────────────────────────────────────────────────────────────

# Safety-first: explicit trading/prediction requests must be intercepted before
# any other handler.  These patterns never reach write-operation tools.
_TRADING_PATTERN = re.compile(
    r"帮我.{0,6}(交易|买入|卖出|下单|购买|清仓)"
    r"|价格预测|未来走势|明天.*涨|明天.*跌|后天.*涨|预测.*股价"
    r"|目标价.{0,4}多少|稳赚|必涨|抄底|追涨",
    re.IGNORECASE,
)

def _match_trading_request(msg: str) -> bool:
    return bool(_TRADING_PATTERN.search(msg))


def _match_official_report_pdf_shadow_candidate(msg: str) -> bool:
    return bool(_OFFICIAL_REPORT_PDF_SHADOW_PATTERN.search(msg or ""))


def _is_official_report_pdf_locator(*queries: str) -> bool:
    return any(_match_official_report_pdf_shadow_candidate(query) for query in queries) and not any(
        _PDF_ANALYSIS_OVERRIDE_RE.search(query) for query in queries
    )


def _match_latest_report_setup_candidate(msg: str) -> bool:
    return bool(_LATEST_REPORT_SETUP_PATTERN.search(msg or ""))


def _unambiguous_report_entity_hint(message: str) -> dict:
    return unambiguous_official_report_entity_hint(message)


def _entity_payload_from_hint(hint: dict, *, source: str) -> dict:
    return {
        "entity_type": "equity",
        "market": hint.get("market") or "CN",
        "symbol": hint.get("symbol") or "",
        "ts_code": hint.get("ts_code") or "",
        "short_name": hint.get("name") or hint.get("symbol") or "",
        "name": hint.get("name") or hint.get("symbol") or "",
        "source": source,
    }


def _ts_code_for_hint(hint: dict) -> str:
    symbol = str(hint.get("symbol") or "")
    market = str(hint.get("market") or "CN").upper()
    return str(hint.get("ts_code") or ts_code_for(market, symbol))


def _match_report(msg: str) -> bool:
    return bool(re.search(r"生成.{0,10}报告|综合报告|分析报告|帮我分析", msg))


def _match_watchlist_add(msg: str) -> bool:
    # Only match explicit add intent — "加入自选" / "添加到自选" — NOT bare "自选股" queries
    return bool(re.search(r"加入自选|添加到自选|添加自选", msg))


def _match_watchlist_view(msg: str) -> bool:
    return bool(re.search(r"查看自选股|自选股列表|我的自选|看看.*自选|自选股.*有哪些", msg))


def _match_compare(msg: str) -> bool:
    """
    C30.5 / C32.2.2: Explicit multi-stock comparison intent.
    '对比' is always explicit. 'vs/versus' is explicit.
    '相比' with ≥2 entities is explicit (handles "那它和五粮液相比呢？").
    '比较' must NOT be an adjective modifier (比较火/热/好/…) and must appear
    with multi-entity separators (、,，和/还是) suggesting ≥2 stocks.
    This prevents '最近哪些行业比较火' from routing to compare.
    """
    # Unambiguously explicit compare words
    if re.search(r"对比|vs\.?\b|versus", msg, re.IGNORECASE):
        return True
    # "相比" as comparison verb: "A和B相比" / "A与B相比" / "A跟B相比"
    if re.search(r"相比", msg) and re.search(r"[和与跟、,，]", msg):
        return True
    # "比较" as adjective/adverb is NOT a compare trigger
    if re.search(r"比较[火热冷强弱好差高低多少大小贵便]", msg):
        return False
    # "比较" as verb only when separators suggest multiple entities
    if re.search(r"比较", msg) and re.search(r"[、,，和]|还是", msg):
        return True
    return False


def _match_industry(msg: str) -> bool:
    return bool(re.search(r"行业|热点|板块|哪些值得|热门", msg))


def _match_anomaly(msg: str) -> bool:
    return bool(
        (re.search(r"为什么|原因|涨|跌|异动", msg) and re.search(r"股票|股", msg))
    )


def _match_quote(msg: str) -> bool:
    return bool(re.search(r"现在多少|当前价|股价|最新价|报价", msg))


def _match_company_news(msg: str) -> bool:
    return bool(re.search(r"新闻|消息|资讯", msg)) and not re.search(
        r"催化|影响|风险|为什么|异动原因|解读|对比", msg,
    )


def _match_recent_report(msg: str) -> bool:
    return bool(re.search(
        r"历史报告|之前的报告|上次报告|查报告|最近.*报告|上一份报告|解释.*报告|报告.*解释|最新报告|我的报告",
        msg,
    ))


# ── Stock extraction helper ────────────────────────────────────────────────────

def _extract_stock_hint(msg: str) -> dict:
    """
    Best-effort extraction of {market, symbol, name_query} from user message.
    C32.2.3: expanded A-share name mapping.
    """
    ts_code = re.search(r"(?<!\d)(\d{6})\.(SH|SZ|BJ)(?![A-Z0-9])", msg, re.IGNORECASE)
    if ts_code:
        symbol = ts_code.group(1)
        return {"market": "CN", "symbol": symbol, "name": symbol, "query": ts_code.group(0)}
    # Generic CN code: 6-digit number
    m = re.search(r"(?<!\d)(\d{6})(?!\d)", msg)
    if m:
        return {"market": "CN", "symbol": m.group(1), "name": m.group(1), "query": m.group(1)}
    return {}


def _memory_entity_hints(memory_context: object | None) -> list[dict]:
    entities: list[dict] = []
    for entity in getattr(memory_context, "active_entities", []) or []:
        if getattr(entity, "type", "") != "stock" or not getattr(entity, "code", ""):
            continue
        entities.append({
            "entity_type": "equity",
            "market": getattr(entity, "market", "") or "CN",
            "symbol": getattr(entity, "code", ""),
            "short_name": getattr(entity, "name", "") or getattr(entity, "code", ""),
            "name": getattr(entity, "name", "") or getattr(entity, "code", ""),
            "source": "conversation_context",
        })
    return entities


async def _resolve_current_query_entities(
    db: AsyncSession,
    *,
    raw_query: str,
    effective_query: str,
    memory_context: object | None,
    resolved_result: dict | None = None,
) -> dict:
    """Resolve explicit entities from the current user query before skill routing."""
    context_entities = _memory_entity_hints(memory_context)
    debug: dict = {
        "chat_entity_pipeline_version": _CHAT_ENTITY_PIPELINE_VERSION,
        "raw_query": raw_query,
        "effective_query": effective_query,
        "resolver_called": False,
        "resolver_result_count": 0,
        "resolved_entities": [],
        "primary_entity": None,
        "context_source": "none",
        "failure_reason": "",
    }
    try:
        debug["resolver_called"] = True
        resolved = resolved_result or await security_entity_resolver.resolve(
            db,
            raw_query,
            context_entities=context_entities,
            min_confidence=0.72,
        )
        entities = [entity.to_dict() for entity in (resolved.get("entities") or [])]
        context_source = "raw_query_explicit"
        if not entities and effective_query and effective_query != raw_query:
            resolved = await security_entity_resolver.resolve(
                db,
                effective_query,
                context_entities=context_entities,
                min_confidence=0.72,
            )
            entities = [entity.to_dict() for entity in (resolved.get("entities") or [])]
            context_source = "effective_query"
        primary = entities[0] if entities else None
        debug.update({
            "resolver_result_count": len(entities),
            "resolved_entities": entities,
            "primary_entity": primary,
            "context_source": context_source if primary else "none",
            "ambiguity": bool(resolved.get("ambiguity")),
            "resolver_candidates": resolved.get("candidates", [])[:8],
            "record_count_by_market": resolved.get("record_count_by_market", {}),
            "index_version": resolved.get("index_version"),
            "failure_reason": "" if primary else "ENTITY_NOT_RESOLVED",
        })
        return debug
    except Exception as exc:
        debug.update({
            "failure_reason": f"RESOLVER_ERROR:{type(exc).__name__}",
            "resolver_error": str(exc)[:160],
        })
        return debug


async def _recent_unambiguous_report_entity_hint(
    db: AsyncSession,
    *,
    session_id: uuid.UUID | None,
    current_query: str,
    user_id: uuid.UUID,
) -> dict:
    if session_id is None:
        return {}
    try:
        from app.core.database import AsyncSessionLocal  # noqa: PLC0415
        from sqlalchemy import desc, select  # noqa: PLC0415
        from app.models.chat import ChatMessage  # noqa: PLC0415

        stmt = (
            select(ChatMessage.content)
            .where(ChatMessage.session_id == session_id, ChatMessage.user_id == user_id, ChatMessage.role == "user")
            .order_by(desc(ChatMessage.created_at))
            .limit(6)
        )
        async with AsyncSessionLocal() as recent_db:
            memory = await asyncio.wait_for(_mem.get_memory(recent_db, session_id, user_id), timeout=4.0)
            if memory.get("pending_subject_clarification"):
                return {}
            if memory.get("last_turn_id"):
                subjects = memory.get("recent_symbols") or []
                if not subjects:
                    return {}
                return {**subjects[0], "source": "committed_context", "context_version": int(memory.get("context_version") or 0)}
            result = await asyncio.wait_for(recent_db.execute(stmt), timeout=6.0)
            rows = result.scalars().all()
        current = (current_query or "").strip()
        for content in rows:
            text = str(content or "").strip()
            if text == current:
                continue
            hint = _unambiguous_report_entity_hint(text)
            if hint:
                return {**hint, "source": "recent_session_user_message"}
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "official_report_pdf recent entity hint unavailable session=%s error_class=%s",
            session_id,
            type(exc).__name__,
        )
    return {}


def _entity_hint_from_payload_or_memory(entity_payload: dict, memory_context: object | None, raw_query: str) -> dict:
    primary = entity_payload.get("primary_entity") if isinstance(entity_payload, dict) else None
    if isinstance(primary, dict) and primary.get("symbol"):
        return {
            "market": primary.get("market") or "CN",
            "symbol": primary.get("symbol"),
            "name": primary.get("short_name") or primary.get("name") or primary.get("symbol"),
            "ts_code": primary.get("ts_code"),
            "source": "resolver_primary_entity",
        }
    for entity in getattr(memory_context, "active_entities", []) or []:
        if getattr(entity, "type", "") == "stock" and getattr(entity, "code", ""):
            return {
                "market": getattr(entity, "market", "") or "CN",
                "symbol": getattr(entity, "code", ""),
                "name": getattr(entity, "name", "") or getattr(entity, "code", ""),
                "source": "memory_context",
            }
    return _unambiguous_report_entity_hint(raw_query)


async def _handle_official_report_pdf_direct(
    msg: str,
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    entity_hint: dict,
    session_id: uuid.UUID | None,
) -> OrchestratorResult:
    from app.services.report_period import parse_report_period

    period = parse_report_period(msg)
    if period.conflict:
        return OrchestratorResult(
            answer="请明确要查找的单个报告期间或报告 ID。" + _DISCLAIMER,
            metadata={"status": "clarification_required", "error_code": "REPORT_PERIOD_CONFLICT"},
        )
    report_type = period.report_type or "annual"
    if report_type != "annual":
        return OrchestratorResult(
            answer="当前官方报告 PDF 工具仅支持年度报告；未返回其他期间链接。" + _DISCLAIMER,
            metadata={
                "status": "unavailable",
                "error_code": "REPORT_TYPE_UNSUPPORTED",
                "skill_name": "official_report_pdf_direct",
                "skill_data": {
                    "status": "unavailable",
                    "error_code": "REPORT_TYPE_UNSUPPORTED",
                    "report_context": {
                        "symbol": entity_hint.get("symbol"),
                        "market": entity_hint.get("market") or "CN",
                        "report_type": report_type,
                    },
                },
            },
        )
    try:
        from app.core.database import AsyncSessionLocal  # noqa: PLC0415
        from app.services.official_report_domain_service import official_report_domain_service  # noqa: PLC0415

        async with AsyncSessionLocal() as report_db:
            reports = await asyncio.wait_for(
                official_report_domain_service.list_official_annual_reports(
                    report_db,
                    ts_code=_ts_code_for_hint(entity_hint),
                    limit=1,
                    requested_year=period.year,
                ),
                timeout=10.0,
            )
            await asyncio.wait_for(report_db.rollback(), timeout=3.0)
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "official_report_pdf direct lookup failed session=%s error_class=%s",
            session_id,
            type(exc).__name__,
        )
        return OrchestratorResult(
            answer="暂未能读取官方报告索引，请稍后重试。" + _DISCLAIMER,
            metadata={"status": "failed", "error_code": "OFFICIAL_REPORT_LOOKUP_FAILED"},
        )
    report = next(iter(reports), {})
    if not report or not period.matches(
        report.get("report_year"), "annual",
        str(report.get("period_end") or "") or None, report_id=report.get("report_id"),
    ):
        return OrchestratorResult(
            answer="暂未找到该公司的官方年度报告 PDF。" + _DISCLAIMER,
            metadata={"status": "unavailable", "error_code": "OFFICIAL_REPORT_NOT_FOUND"},
        )
    from app.services.research_availability import document_available_at

    disclosure = report.get("disclosure_date")
    if disclosure:
        timestamp = document_available_at(report, disclosure, entity_hint.get("market"))
        if timestamp is None or timestamp > datetime.now(timezone.utc):
            return OrchestratorResult(
                answer="该报告尚未到可验证披露时间，未返回原文链接。" + _DISCLAIMER,
                metadata={"status": "unavailable", "error_code": "REPORT_NOT_AVAILABLE_AT_ANALYSIS_TIME"},
            )
    pdf_url = report.get("pdf_url") or ""
    title = report.get("title") or "官方年度报告"
    year = report.get("report_year")
    answer = (
        f"{entity_hint.get('name') or entity_hint.get('symbol')}的{year or ''}年度报告官方 PDF：{pdf_url}\n\n"
        f"来源：{title}"
        + _DISCLAIMER
    )
    report_context = {
        "report_id": report.get("report_id"),
        "symbol": entity_hint.get("symbol"),
        "market": entity_hint.get("market") or "CN",
        "stock_name": entity_hint.get("name") or entity_hint.get("symbol"),
        "report_year": year,
        "report_type": "annual",
        "pdf_url": pdf_url,
        "source_url": report.get("source_url"),
    }
    return OrchestratorResult(
        answer=answer,
        tool_events=[_tool_event("get_official_reports", "已读取官方年度报告索引", "success")],
        metadata={
            "status": "completed",
            "skill_name": "official_report_pdf_direct",
            "tools_used": ["get_official_reports"],
            "skill_data": {
                "status": "completed",
                "report_context": report_context,
            },
        },
    )


async def _handle_latest_report_setup_direct(
    msg: str,
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    entity_hint: dict,
    session_id: uuid.UUID | None,
) -> OrchestratorResult:
    try:
        from app.core.database import AsyncSessionLocal  # noqa: PLC0415
        from app.agent.report_context import resolve_report_selection  # noqa: PLC0415

        async with AsyncSessionLocal() as report_db:
            selection = await asyncio.wait_for(
                resolve_report_selection(
                    db=report_db,
                    market=entity_hint.get("market") or "CN",
                    symbol=entity_hint["symbol"],
                    stock_name=entity_hint.get("name") or None,
                    question=msg,
                    report_id=None,
                ),
                timeout=10.0,
            )
            await asyncio.wait_for(report_db.rollback(), timeout=3.0)
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "latest_report_setup direct lookup failed session=%s error_class=%s",
            session_id,
            type(exc).__name__,
        )
        return OrchestratorResult(
            answer="暂未能读取最新正式报告索引，请稍后重试。" + _DISCLAIMER,
            metadata={"status": "failed", "error_code": "LATEST_REPORT_SETUP_LOOKUP_FAILED"},
        )

    if not selection.ok:
        return OrchestratorResult(
            answer="暂未找到该公司的最新正式报告上下文。" + _DISCLAIMER,
            metadata={"status": "unavailable", "error_code": selection.error or selection.selection_reason or "LATEST_REPORT_NOT_FOUND"},
        )

    report_context = selection.metadata()
    report_label = report_context.get("title") or "最新正式财报"
    year_label = f"{report_context.get('report_year')}年" if report_context.get("report_year") else ""
    answer = (
        f"已定位到{entity_hint.get('name') or entity_hint['symbol']}的{year_label}{report_label}。"
        "这轮先基于已索引的正式报告建立上下文；如果需要原文，请继续问这份报告的官方 PDF。"
        + _DISCLAIMER
    )
    return OrchestratorResult(
        answer=answer,
        tool_events=[_tool_event("resolve_report_selection", "已定位最新正式报告", "success")],
        metadata={
            "status": "partial_success",
            "skill_name": "latest_report_setup_direct",
            "tools_used": ["resolve_report_selection"],
            "skill_data": {
                "status": "partial_success",
                "report_context": report_context,
            },
            "report_context": report_context,
        },
    )


async def _record_pi_shadow_skipped(
    *,
    content: str,
    session_id: uuid.UUID | None,
    user_id: uuid.UUID,
    entity_payload: dict,
    reason: str,
    shadow_result_callback: Callable | None = None,
) -> None:
    try:
        from app.agent_runtime.contracts import new_id  # noqa: PLC0415
        from app.agent_runtime.shadow_correlation import current_correlation  # noqa: PLC0415
        from app.agent_runtime.shadow_diagnostics import pi_shadow_diagnostics_sink  # noqa: PLC0415
        from app.agent_runtime.shadow_runner import pi_compatible_shadow_runner  # noqa: PLC0415

        if not pi_compatible_shadow_runner.enabled():
            return
        correlation = current_correlation()
        skipped_result = {
            "schema_version": "pi_financial_runtime_v1",
            "trace_id": correlation.get("request_trace_id") or new_id("trace"),
            "run_id": correlation.get("shadow_run_id") or new_id("run"),
            "status": "skipped",
            "reason": reason,
            "agent_id": "official_report_pdf_pi_v1",
            "turn_count": 0,
            "tool_call_count": 0,
            "events": [],
            "findings": [],
            "evidence_ids": [],
            "error": {"code": "PI_SHADOW_SKIPPED"},
            "metrics": {"latency_ms": 0, "model_calls": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0},
            "shadow_input": {
                "conversation_id": str(session_id) if session_id else "",
                "message_snapshot": [],
                "financial_context_snapshot": {},
                "resolved_entity_snapshot": entity_payload,
            },
        }
        try:
            pi_shadow_diagnostics_sink.record(
                raw_query=content, conversation_id=str(session_id) if session_id else "",
                user_id=str(user_id), result=skipped_result, correlation=correlation,
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("pi-compatible skipped diagnostics record failed: %s", exc)
        if shadow_result_callback is not None:
            maybe_awaitable = shadow_result_callback(skipped_result)
            if hasattr(maybe_awaitable, "__await__"):
                await maybe_awaitable
    except Exception as exc:  # noqa: BLE001
        log.debug("pi-compatible skipped diagnostics failed: %s", exc)


def _schedule_pi_official_report_shadow(
    *,
    content: str,
    effective_content: str,
    session_id: uuid.UUID | None,
    user_id: uuid.UUID,
    entity_payload: dict,
    output_language: str,
    memory_context: object | None = None,
    shadow_result_callback: Callable | None = None,
) -> None:
    try:
        from app.agent_runtime.contracts import new_id  # noqa: PLC0415
        from app.agent_runtime.shadow_correlation import current_correlation  # noqa: PLC0415
        from app.agent_runtime.shadow_runner import pi_compatible_shadow_runner  # noqa: PLC0415

        if not pi_compatible_shadow_runner.enabled():
            return

        correlation = current_correlation()
        shadow_trace_id = correlation.get("request_trace_id") or new_id("trace")
        shadow_run_id = correlation.get("shadow_run_id") or new_id("run")

        async def _pi_shadow_run() -> None:
            result: dict | None = None
            try:
                result = await pi_compatible_shadow_runner.run_official_report_pdf_shadow_with_new_session(
                    raw_query=content,
                    normalized_query=effective_content,
                    user_id=str(user_id),
                    conversation_id=str(session_id) if session_id else "",
                    page_context={},
                    memory_context=memory_context,
                    resolved_entity_snapshot=entity_payload,
                    output_language=output_language,
                    correlation=correlation,
                )
                log.debug("pi-compatible shadow result: %s", result.get("status"))
            except asyncio.CancelledError:
                result = {
                    "trace_id": shadow_trace_id,
                    "run_id": shadow_run_id,
                    "status": "cancelled",
                    "agent_id": "official_report_pdf_pi_v1",
                    "metrics": {"latency_ms": 0, "model_calls": 0, "tool_calls": 0},
                    "error": {"code": "PI_SHADOW_CANCELLED"},
                    "events": [],
                    "findings": [],
                    "evidence_ids": [],
                    "shadow_input": {"conversation_id": str(session_id) if session_id else ""},
                }
                raise
            except Exception as exc:  # noqa: BLE001
                result = {
                    "trace_id": shadow_trace_id,
                    "run_id": shadow_run_id,
                    "status": "failed",
                    "agent_id": "official_report_pdf_pi_v1",
                    "metrics": {"latency_ms": 0, "model_calls": 0, "tool_calls": 0},
                    "error": {"code": f"PI_SHADOW_{type(exc).__name__.upper()}"},
                    "events": [],
                    "findings": [],
                    "evidence_ids": [],
                    "shadow_input": {"conversation_id": str(session_id) if session_id else ""},
                }
                log.debug("pi-compatible shadow task failed: %s", exc)
            finally:
                if result is not None:
                    try:
                        from app.agent_runtime.shadow_diagnostics import pi_shadow_diagnostics_sink  # noqa: PLC0415

                        pi_shadow_diagnostics_sink.record(
                            raw_query=content,
                            conversation_id=str(session_id) if session_id else "",
                            user_id=str(user_id),
                            result=result,
                            correlation=correlation,
                        )
                    except Exception as exc:  # noqa: BLE001
                        log.debug("pi-compatible shadow diagnostics failed: %s", exc)
            if shadow_result_callback is not None:
                maybe_awaitable = shadow_result_callback(result)
                if hasattr(maybe_awaitable, "__await__"):
                    await maybe_awaitable

        task = asyncio.create_task(_pi_shadow_run())

        def _consume_pi_shadow_error(done_task: asyncio.Task) -> None:
            if done_task.cancelled():
                log.debug("pi-compatible shadow task cancelled")
            elif (error := done_task.exception()) is not None:
                log.debug("pi-compatible shadow task failed: %s", type(error).__name__)

        task.add_done_callback(_consume_pi_shadow_error)
    except Exception as exc:  # noqa: BLE001
        log.debug("pi-compatible shadow scheduling failed: %s", exc)


# ── Intent handlers (async, use real tools) ────────────────────────────────────

async def _handle_anomaly(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    result = await StockAnomalySkill().run(
        msg, SkillContext(db=db, user_id=str(user_id), tool_registry=_registry),
    )
    skill_data = result.data or {}
    return OrchestratorResult(
        answer=result.answer, tool_events=result.tool_events, cards=result.cards,
        metadata={"skill_name": result.skill_name, "skill_data": skill_data,
                  "fulfillment": skill_data.get("fulfillment"),
                  "status": skill_data.get("status") or ("completed" if result.ok else "failed")},
    )

async def _handle_industry(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    events: list = []
    cards:  list = []

    hot = await _registry.call("get_industry_hot_tool", db, market="CN", limit=8)
    events.append(_result_tool_event(hot))
    if hot.ok:
        cards.extend(hot.cards)

    if hot.ok and hot.data and hot.data.get("items"):
        items = hot.data["items"]
        rows  = "\n".join(
            f"- **{it['name']}**：热度 {it['hotScore']:.2f}，涨跌 {it['changePct']}"
            for it in items
        )
        answer = (
            "以下为当前申万行业热度排行（基于成交额 × 涨跌幅综合评分），"
            "仅作研究线索，不代表投资价值判断。\n\n"
            + rows
            + _DISCLAIMER
        )
    else:
        answer = "行业热度数据暂不可用，请稍后再试。" + _DISCLAIMER

    return OrchestratorResult(answer=answer, tool_events=events, cards=cards)


async def _handle_watchlist_view(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    events: list = []
    cards:  list = []

    wl = await _registry.call("get_watchlist_tool", db, user_id=str(user_id))
    events.append(_result_tool_event(wl))
    if wl.ok:
        cards.extend(wl.cards)

    if wl.ok and wl.data:
        count = wl.data["count"]
        if count == 0:
            answer = "你的自选股列表目前为空。可以说「把 688146 加入自选」来添加。" + _DISCLAIMER
        else:
            answer = f"你的自选股共 **{count}** 只。" + _DISCLAIMER
    else:
        answer = "自选股数据暂不可用，请稍后再试。" + _DISCLAIMER

    return OrchestratorResult(answer=answer, tool_events=events, cards=cards)


async def _handle_quote(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    hint = _extract_stock_hint(msg)
    events: list = []
    cards:  list = []

    if not hint:
        return OrchestratorResult(
            answer="请告诉我您想查询哪只股票的行情，例如：688146 现在多少钱？" + _DISCLAIMER,
        )

    resolve = await _registry.call("resolve_stock_tool", db,
                                   query=hint.get("query", ""),
                                   market=hint.get("market", "CN"))
    events.append(_result_tool_event(resolve))
    stock = resolve.data if resolve.ok else {
        "market": hint.get("market", "CN"),
        "symbol": hint.get("symbol", ""),
        "name":   hint.get("name", ""),
    }

    quote = await _registry.call("get_quote_tool", db,
                                  market=stock["market"], symbol=stock["symbol"],
                                  name=stock.get("name", stock["symbol"]))
    events.append(_result_tool_event(quote))
    quote_text = format_quote_snapshot(quote.data) if quote.ok else ""
    if quote_text:
        cards.extend(quote.cards)
        answer = f"**{stock.get('name', stock['symbol'])}（{stock['market']}/{stock['symbol']}）** {quote_text}。" + _DISCLAIMER
    else:
        answer = f"行情数据暂不可用（{stock['market']}/{stock['symbol']}），请稍后再试。" + _DISCLAIMER

    return OrchestratorResult(answer=answer, tool_events=events, cards=cards)


async def _handle_news(
    msg: str, db: AsyncSession, user_id: uuid.UUID, *, resolved_result: dict | None = None,
) -> OrchestratorResult:
    from app.services.company_news_digest import company_news_digest, news_window, render_company_news

    cutoff = datetime.now(timezone.utc)
    try:
        resolved = resolved_result if resolved_result is not None else await asyncio.wait_for(
            security_entity_resolver.resolve(db, msg, market_hint="CN", min_confidence=0.72), timeout=6,
        )
    except Exception as exc:
        log.warning("company_news_resolution_failed error_class=%s", type(exc).__name__)
        return OrchestratorResult(
            answer="证券主数据查询暂不可用，未发布个股消息。" + _DISCLAIMER,
            metadata={"route": "company_news", "fulfillment": "unavailable", "reason_code": "COMPANY_NEWS_QUERY_FAILED"},
        )
    entities = resolved.get("entities") or []
    requested = {match["symbol"] for match in _EXPLICIT_CN_SECURITY_RE.finditer(msg)}
    entity = entities[0] if len(entities) == 1 and not resolved.get("ambiguity") else None
    if entity is None or entity.market != "CN" or not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", entity.ts_code or "") or (
        requested and requested != {entity.symbol}
    ):
        return OrchestratorResult(
            answer="请提供一个可确认的 A 股公司名称或完整证券代码，再查询该公司的消息。" + _DISCLAIMER,
            metadata={
                "route": "company_news", "status": "clarification_required", "fulfillment": "unavailable",
                "reason_code": "COMPANY_NEWS_SUBJECT_UNRESOLVED",
            },
        )

    name = getattr(entity, "short_name", None) or entity.symbol
    try:
        window = news_window(msg, cutoff)
    except ValueError:
        return OrchestratorResult(
            answer="请指定一个新闻时间范围，例如近72小时、近7天、今天或昨天；目前最多检索近30天。" + _DISCLAIMER,
            metadata={"route": "company_news", "fulfillment": "unavailable", "status": "clarification_required",
                      "reason_code": "NEWS_WINDOW_NEEDS_CLARIFICATION"},
        )
    digest = await company_news_digest(db, ts_code=entity.ts_code, company_name=name, window=window,
                                      include_media=not bool(re.search(r"官方|公告|披露", msg)))
    subject = {"market": "CN", "symbol": entity.symbol, "ts_code": entity.ts_code, "name": name}
    scope = {**subject, "window_start": digest['window_start'], "window_end": digest['window_end'],
             "analysis_as_of": digest['as_of'], "source_policy": digest['policy_version']}
    metadata = {
        **scope, "canonical_subject": subject, "route": "company_news", "response_kind": "news",
        "fulfillment": digest['fulfillment'], "reason_code": digest['reason_code'],
        "as_of": digest['as_of'], "coverage": digest['coverage'], "limitations": digest['limitations'],
        "sources": [{"source_name": row['source'], "source_url": row['source_url'], "source_type": row['source_type']}
                    for row in digest['records']],
        "source_status": {"official": digest['official_status'], "media": digest['media_status']},
    }
    if digest['records']:
        metadata["checked_publication"] = {
            "kind": "company_news", "scope": scope, "records": digest['records'],
            "source_count": len(digest['records']), "fulfillment": digest['fulfillment'],
        }
    return OrchestratorResult(
        answer=render_company_news(digest, name=name, ts_code=entity.ts_code, window=window) + _DISCLAIMER,
        metadata=metadata,
    )


def _industry_ranking_label(query: str) -> str | None:
    ranking = r"收盘(?:热门股|热股)?(?:排行|排名|榜)|盘中(?:热门股|热股)?(?:排行|排名|榜)|热门股|热股|股票热度排行|股票热度排名"
    if not re.search(ranking, query) or re.search(
        r"新闻|消息|资讯|公告|受益|投资|买入|卖出", query,
    ):
        return None
    match = re.search(r"([\u4e00-\u9fffA-Za-z0-9·&-]{1,24})\s*(?:行业|板块)", query)
    if re.search(r"行业|板块", query):
        return _strip_ranking_query_prefix(match[1]) if match else ""
    direct = re.fullmatch(rf"\s*([\u4e00-\u9fffA-Za-z0-9·&-]{{0,24}}?)\s*(?:{ranking})(?:排行|排名|榜)?[？?。]?\s*", query)
    return _strip_ranking_query_prefix(direct[1]) if direct else None


def _strip_ranking_query_prefix(label: str) -> str:
    return re.sub(r"^(?:(?:请问|请查|查一下|帮我看看|最近|近期|当前|目前|最新))+", "", label)


async def _handle_industry_ranking(label: str, db: AsyncSession, *, ranking_kind: str | None = None) -> OrchestratorResult:
    from app.services.chat_company_news import markdown_label
    from app.services.chat_industry_ranking import (
        MAX_AGE_DAYS, SEMICONDUCTOR_CODE, SEMICONDUCTOR_NAME, industry_ranking_publication,
    )
    from app.services.shared_daily import PILOT_INDUSTRIES

    route = "industry_hot_stocks"
    cutoff = datetime.now(timezone.utc)
    if not label:
        return OrchestratorResult(
            answer="请提供一个明确的行业名称或申万分类代码，再查询热门股。" + _DISCLAIMER,
            metadata={"route": route, "status": "clarification_required", "fulfillment": "unavailable"},
        )
    try:
        if ranking_kind is not None:
            scope, records, reason = await industry_ranking_publication(db, label, cutoff, ranking_kind=ranking_kind)
        else:
            scope, records, reason = await industry_ranking_publication(db, label, cutoff)
            shared_pilot = settings.tushare_shared_daily_enabled and (
                label in PILOT_INDUSTRIES or any(label == name for _, name in PILOT_INDUSTRIES.values())
            )
            can_try_close = reason in {
                "INDUSTRY_RANKING_SNAPSHOT_MISSING", "INDUSTRY_RANKING_SNAPSHOT_STALE",
                "INDUSTRY_RANKING_PROVENANCE_UNVERIFIED",
            } or (shared_pilot and reason == "INDUSTRY_RANKING_NOT_COVERED")
            if not records and (shared_pilot or label in {SEMICONDUCTOR_CODE, SEMICONDUCTOR_NAME}) and can_try_close:
                close = await industry_ranking_publication(db, label, cutoff, ranking_kind="close")
                if close[1] or shared_pilot:
                    scope, records, reason = close
    except Exception as exc:
        log.warning("industry_ranking_lookup_failed error_class=%s", type(exc).__name__)
        scope, records, reason = None, [], "INDUSTRY_RANKING_QUERY_FAILED"
    metadata = {"route": route, "fulfillment": "unavailable", "reason_code": reason}
    display_label = markdown_label(label)
    if not records or scope is None:
        notes = {
            "INDUSTRY_RANKING_NOT_COVERED": f"「{display_label}」分类暂未覆盖，无法提供其热门股排行。",
            "INDUSTRY_RANKING_CLASSIFICATION_AMBIGUOUS": "有多个同名行业分类，请提供准确的申万分类代码。",
            "INDUSTRY_RANKING_SNAPSHOT_MISSING": (
                f"「{display_label}」暂无已收录收盘榜快照。" if ranking_kind == "close"
                else f"「{display_label}」暂无已收录排行快照。"
            ),
            "INDUSTRY_RANKING_SNAPSHOT_STALE": f"「{display_label}」最近的排行快照已过期。",
            "INDUSTRY_RANKING_SNAPSHOT_FUTURE": "榜单交易日晚于本轮查询时点，无法发布。",
            "INDUSTRY_RANKING_QUERY_FAILED": "排行查询暂不可用，请稍后再试。",
            "INDUSTRY_RANKING_SHARED_COVERAGE_INSUFFICIENT": f"「{display_label}」本批收盘数据的可核对成分覆盖不足，暂不发布榜单。",
        }
        return OrchestratorResult(
            answer=notes.get(reason, "排行快照缺少可核对的来源、时点或成分版本，未发布榜单。") + _DISCLAIMER,
            metadata=metadata,
        )
    fulfillment = "partial" if scope["eligible_count"] < scope["constituent_count"] else "fulfilled"
    metadata.update(fulfillment=fulfillment, checked_publication={
        "kind": route, "scope": scope, "records": records, "source_count": len(records), "fulfillment": fulfillment,
    })
    lines = "\n".join(
        f"{row['rank']}. {markdown_label(row['name'])}（{row['symbol']}） · 热度 {row['score']:.4f}"
        for row in records
    )
    is_close = scope["ranking_kind"] == "close"
    kind_label = "收盘榜" if is_close else "盘中榜"
    time_label = "日线获取时间" if is_close else "供应商观察截至"
    return OrchestratorResult(
        answer=(
            f"### {markdown_label(scope['industry_name'])}热门股排行 · {kind_label}\n\n"
            f"申万第 {scope['industry_level']} 级 · {scope['industry_code']}。"
            f"交易日 {scope['trade_date']}，{time_label} {scope['observed_at']}。\n\n"
            f"{lines}\n\n"
            f"展示 {len(records)} 条，计分覆盖 {scope['eligible_count']}/{scope['constituent_count']} 只成分股"
            f"（{scope['coverage_pct']:.1f}%）。"
            f"来源 {scope['source']}，评分版本 {scope['score_version']}。"
            "评分采用行业内归一化后的 0.7 × 成交额 + 0.3 × 涨跌幅绝对值。"
            f"仅展示最近 {MAX_AGE_DAYS} 个自然日内的合格快照。"
            + _DISCLAIMER
        ),
        metadata=metadata,
    )


def _unavailable_official_news_result(
    *, reason_code: str, message: str, route: str, canonical_subject: dict | None = None,
) -> OrchestratorResult:
    answer = (
        "## 结论摘要\n\n"
        f"{message}\n\n"
        "## 近期官方事件\n\n"
        "暂无可展示事件。\n\n"
        "## 事件可能影响与已知事实\n\n"
        "没有已批准来源支持该问题，因此不进行影响推断。\n\n"
        "## 数据范围与局限\n\n"
        "仅允许使用已持久化的 CNINFO 官方披露与已索引官方报告；"
        "未使用财经媒体、网页新闻聚合或模型记忆补充事实。\n\n"
        "## 来源\n\n"
        "无可用的已批准来源。"
        + _DISCLAIMER
    )
    return OrchestratorResult(
        answer=answer,
        metadata={
            "route": route,
            **({"canonical_subject": canonical_subject} if canonical_subject else {}),
            "fulfillment": "unavailable",
            "reason_code": reason_code,
            "scope": "unapproved_industry_theme_research" if route == "industry_news" else route,
            "sources": [],
            "as_of": None,
            "limitations": ["当前没有已批准的行业、市场或主题新闻来源。"],
            "requires_symbol": False,
            "coverage": "approved_cninfo_only",
            "quality": "unavailable",
        },
    )


async def _handle_official_company_research(
    msg: str,
    db: AsyncSession,
    user_id: uuid.UUID,
) -> OrchestratorResult:
    """Answer from persisted CNINFO metadata only; no provider or LLM call."""
    route = "official_report_analysis" if _OFFICIAL_REPORT_ANALYSIS_RE.search(msg) else "official_company_events"
    resolved = await security_entity_resolver.resolve(db, msg, market_hint="CN", min_confidence=0.72)
    if resolved.get("ambiguity") or len(resolved.get("entities") or []) > 1:
        return _unavailable_official_news_result(
            reason_code="AMBIGUOUS_COMPANY",
            message="无法唯一确认目标公司，未查询或生成官方事件。",
            route=route,
        )
    entities = resolved.get("entities") or []
    if not entities:
        return _unavailable_official_news_result(
            reason_code="COMPANY_NOT_RESOLVED",
            message="无法从已持久化证券主数据确认目标公司，未查询或生成官方事件。",
            route=route,
        )

    entity = entities[0]
    market = str(getattr(entity, "market", "") or "CN").upper()
    symbol = str(getattr(entity, "symbol", "") or "")
    company_name = str(
        getattr(entity, "short_name", "")
        or getattr(entity, "full_name", "")
        or symbol
    )
    subject = {"market": market, "symbol": symbol, "name": company_name}
    result = await official_company_event_service.list_persisted_events(
        db,
        market=market,
        symbol=symbol,
        company_name=company_name,
        limit=8,
    )
    from app.services.research_availability import document_available_at

    cutoff = datetime.now(timezone.utc)
    raw_events = result.get("events") or []
    events = [
        event for event in raw_events
        if (timestamp := document_available_at(event, event.get("published_at"), market)) is not None
        and timestamp <= cutoff
    ]
    fulfillment = result.get("fulfillment") or "unavailable"
    reason_code = result.get("reason_code")
    if len(events) < len(raw_events):
        fulfillment = "partial"
        reason_code = "EVENTS_EXCLUDED_BY_AVAILABILITY"
    requested_event_types = {
        event_type
        for event_type, pattern in _REQUESTED_OFFICIAL_EVENT_TYPES
        if pattern.search(msg)
    }
    if requested_event_types and events:
        events = [event for event in events if event.get("event_type") in requested_event_types]
        if not events:
            return _unavailable_official_news_result(
                reason_code="NO_MATCHING_PERSISTED_CNINFO_EVENTS",
                message=(
                    f"已持久化 CNINFO 数据中未找到 {company_name} 与所询问事件类型匹配的官方披露，"
                    "未使用其它公告或新闻替代。"
                ),
                route=route, canonical_subject=subject,
            )
    if not events:
        return _unavailable_official_news_result(
            reason_code=reason_code or "NO_PERSISTED_CNINFO_EVENTS",
            message=f"未找到 {company_name} 可公开展示的已持久化 CNINFO 官方事件，未补充或编造事件。",
            route=route, canonical_subject=subject,
        )

    event_lines = "\n".join(
        f"- **公告标题：** {event['title']}  \n"
        f"  **发布日期：** {event['published_at']}  \n"
        f"  **事件类型：** {event['event_type']}  \n"
        f"  **官方来源链接：** {event['source_url']}"
        for event in events
    )
    fact_lines = "\n".join(
        f"- {event['published_at']}：已确认 CNINFO 披露《{event['title']}》；"
        "仅确认公告元数据，不从标题推断确定性市场影响。"
        for event in events[:5]
    )
    as_of_text = result.get("as_of") or "unavailable"
    coverage_note = (
        "本回答仅覆盖系统中已持久化且同时具有披露日期和 CNINFO 官方链接的记录。"
        "未触发任何实时抓取。"
    )
    if route == "official_report_analysis":
        fulfillment = "partial"
        reason_code = "REPORT_RAG_EVIDENCE_NOT_RENDERED"
        coverage_note += (
            " 当前确定性路径展示官方报告事件元数据；报告正文重点仅在既有 Report RAG "
            "具备可引用证据时由原有报告分析链路提供，本回答不以标题代替正文分析。"
        )

    answer = (
        "## 结论摘要\n\n"
        f"找到 {company_name} {len(events)} 项可核验的近期官方披露。"
        f"当前履约状态为 `{fulfillment}`。\n\n"
        "## 近期官方事件\n\n"
        f"{event_lines}\n\n"
        "## 事件可能影响与已知事实\n\n"
        f"{fact_lines}\n\n"
        "## 数据范围与局限\n\n"
        f"{coverage_note} 数据快照时间：{as_of_text}。不对事件作投资建议或确定性影响判断。\n\n"
        "## 来源\n\n"
        "上述每项事件均来自 CNINFO 官方来源链接，发布日期随事件逐项列示。"
        + _DISCLAIMER
    )
    public_events = [dict(event) for event in events]
    return OrchestratorResult(
        answer=answer,
        tool_events=[{
            "name": route,
            "status": "success" if fulfillment == "fulfilled" else "partial",
            "detail": f"读取 {len(events)} 项已持久化 CNINFO 官方事件",
            "event_type": "tool_completed",
            "permission_level": "read_only",
            "ok": True,
            "source": "CNINFO",
        }],
        metadata={
            "canonical_subject": {"market": market, "symbol": symbol, "name": company_name},
            "route": route,
            "fulfillment": fulfillment,
            "reason_code": reason_code,
            "coverage": result.get("coverage"),
            "quality": "partial" if route == "official_report_analysis" else result.get("quality"),
            "as_of": max(str(event["published_at"]) for event in events),
            "events": public_events,
        },
    )


def _format_grounded_fact(
    label: str,
    fact: dict,
    *,
    module: str,
    metric: str,
) -> tuple[str, dict, dict] | None:
    projection = project_stock_eod_display(module=module, metric=metric, fact=fact)
    evidence = projection.get("evidence")
    if projection.get("status") != "fulfilled" or evidence is None:
        return None
    unit = evidence.get("display_unit") or ""
    as_of = evidence["as_of"]
    display_value = evidence["display_value"]
    report_period = module == "financial"
    period_label = "报告期" if report_period else "数据日期"
    line = f"- **{label}：** {display_value}{unit}（{period_label}：{as_of}；来源：Tushare）"
    lineage = ("batch_id", "input_hash", "fetched_at", "ts_code", "price_basis")
    evidence = {**evidence, "available_at": fact.get("available_at"),
                **{key: fact[key] for key in lineage if key in fact}}
    claim = claim_from_evidence(evidence)
    claim["rendered_text"] = line
    return line, evidence, claim


async def _handle_stock_eod_research(
    msg: str,
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    resolved_result: dict | None = None,
) -> OrchestratorResult:
    """Deterministic EOD research; no LLM numeric completion or news fallback."""
    if requests_historical_decision(msg):
        return OrchestratorResult(
            answer=HISTORICAL_UNAVAILABLE_TEXT + _DISCLAIMER,
            metadata={"status": "rejected", "error_code": HISTORICAL_UNAVAILABLE},
        )

    resolved = resolved_result or await security_entity_resolver.resolve(db, msg, market_hint="CN", min_confidence=0.72)
    entities = resolved.get("entities") or []
    requested_symbols = {
        match["symbol"]
        for match in _EXPLICIT_CN_SECURITY_RE.finditer(msg)
    }
    unconfirmed = requested_symbols - {entity.symbol for entity in entities}
    if resolved.get("ambiguity") or len(entities) > 1 or (entities and unconfirmed):
        mentioned = [
            {"market": item.market, "symbol": item.symbol, "ts_code": getattr(item, "ts_code", ""),
             "name": getattr(item, "short_name", "") or item.symbol}
            for item in entities[:5]
        ]
        codes = "、".join(item["ts_code"] or item["symbol"] for item in mentioned)
        if unconfirmed:
            missing = "、".join(sorted(unconfirmed))
            message = f"证券主数据未确认 {missing}。请核对后指定一只证券。"
        else:
            message = f"盘后行情每次查询一只证券。请指定要查看的代码{f'（{codes}）' if codes else ''}。"

        return OrchestratorResult(
            answer=message + _DISCLAIMER,
            metadata={
                "route": "stock_eod_research", "status": "clarification_required",
                "fulfillment": "unavailable", "reason_code": "AMBIGUOUS_COMPANY",
                "mentioned_subjects": mentioned,
            },
        )
    if not entities:
        return OrchestratorResult(
            answer="请提供要查询的公司名称或六位 A 股代码，我才能查询该公司的行情或估值。" + _DISCLAIMER,
            metadata={"route": "stock_eod_research", "status": "clarification_required", "requires_symbol": True,
                      "fulfillment": "unavailable", "reason_code": "COMPANY_NOT_RESOLVED"},
        )
    entity = entities[0]
    market = str(getattr(entity, "market", "") or "CN").upper()
    symbol = str(getattr(entity, "symbol", "") or "")
    canonical_ts_code = str(
        getattr(entity, "ts_code", "")
        or ts_code_for(market, symbol, str(getattr(entity, "exchange", "") or ""))
    )
    company_name = str(getattr(entity, "short_name", "") or getattr(entity, "full_name", "") or symbol)
    if db is not None:
        # Security and memory reads are complete. The gateway acquires a connection for its own short read.
        await db.rollback()
    request_code = {"ts_code": canonical_ts_code} if qualified_cn_codes(msg) or settings.tushare_shared_daily_enabled else {}
    snapshot = await tushare_eod_gateway.get_company_snapshot(market, symbol, **request_code)
    if (
        snapshot.get("ts_code") not in (None, "", canonical_ts_code)
        or snapshot.get("symbol") not in (None, "", symbol)
        or snapshot.get("market") not in (None, "", market)
    ):
        return OrchestratorResult(
            answer="行情来源的证券标识与请求不符，本次未展示数据。" + _DISCLAIMER,
            metadata={"route": "stock_eod_research", "fulfillment": "unavailable",
                      "reason_code": "MARKET_DATA_SECURITY_MISMATCH", "market": market, "symbol": symbol},
        )
    modules = snapshot.get("modules") or {}
    profile = modules.get("profile") or {}
    quote = modules.get("quote") or {}
    valuation = modules.get("valuation") or {}
    financial = modules.get("financial") or {}

    quote_labels = {
        "close": "最近交易日收盘", "change": "涨跌额", "pct_chg": "涨跌幅",
        "vol": "成交量", "amount": "成交额",
    }
    valuation_labels = {
        "pe_ttm": "市盈率 TTM", "pb": "市净率", "ps_ttm": "市销率 TTM",
        "turnover_rate": "换手率", "total_mv": "总市值", "circ_mv": "流通市值",
    }
    financial_labels = {
        "roe": "ROE", "roe_waa": "加权 ROE", "roa": "ROA",
        "grossprofit_margin": "毛利率", "netprofit_margin": "净利率",
        "debt_to_assets": "资产负债率", "netprofit_yoy": "净利润同比",
    }
    profile_labels = {
        "name": "公司简称", "fullname": "公司全称", "industry": "所属行业", "exchange": "交易所",
    }
    profile_lines = []
    for key, label in profile_labels.items():
        fact = (profile.get("fields") or {}).get(key) or {}
        value = fact.get("value")
        if value not in (None, ""):
            profile_lines.append(f"- **{label}：** {value}（来源：Tushare）")
    rendered = []
    display_rejections = []
    for module_key, module_data, labels in (
        ("quote", quote, quote_labels),
        ("valuation", valuation, valuation_labels),
        ("financial", financial, financial_labels),
    ):
        for key, label in labels.items():
            fact = (module_data.get("fields") or {}).get(key, {})
            item = _format_grounded_fact(
                label, fact, module=module_key, metric=key
            )
            if item is not None:
                rendered.append((module_key, *item))
            elif fact.get("value") not in (None, ""):
                display_rejections.append(f"{module_key}:{key}")
    quote_lines = [line for module_key, line, _, _ in rendered if module_key == "quote"]
    valuation_lines = [line for module_key, line, _, _ in rendered if module_key == "valuation"]
    financial_lines = [line for module_key, line, _, _ in rendered if module_key == "financial"]
    evidence_basis = [evidence for _, _, evidence, _ in rendered]
    checked_claims = [claim for _, _, _, claim in rendered]
    report_periods = sorted({
        evidence["report_period"]
        for evidence in evidence_basis
        if isinstance(evidence.get("report_period"), str) and evidence["report_period"]
    })

    eod_fact_lines = quote_lines + valuation_lines + financial_lines
    fulfillment = snapshot.get("fulfillment") if eod_fact_lines else "unavailable"
    reason_code = snapshot.get("reason_code") if fulfillment == "unavailable" else (
        "PARTIAL_EOD_COVERAGE" if fulfillment == "partial" else None
    )
    if display_rejections:
        fulfillment = "partial" if eod_fact_lines else "unavailable"
        reason_code = "EOD_DISPLAY_NORMALIZATION_UNAVAILABLE"
    answer = (
        "## 结论摘要\n\n"
        + (f"{company_name}（{symbol}）已取得可追溯的最近交易日或财务披露数据；当前状态为 `{fulfillment}`。"
           if eod_fact_lines else f"{company_name}（{symbol}）当前没有已验证的盘后或财务事实。")
        + "\n\n## 公司资料\n\n" + ("\n".join(profile_lines) or "暂缺已验证的公司资料。")
        + "\n\n## 最近交易日表现\n\n" + ("\n".join(quote_lines) or "暂缺已验证的最近交易日行情。")
        + "\n\n## 估值与交易活跃度（仅可用字段）\n\n" + ("\n".join(valuation_lines) or "暂缺已验证的估值与交易活跃度数据。")
        + "\n\n## 最近已披露财务指标\n\n" + ("\n".join(financial_lines) or "暂缺已验证的财务指标。")
        + "\n\n## 数据范围与限制\n\n数据为最近可取得的盘后 EOD 或已披露报告期数据，不是实时行情；"
          "本路由不混入公告标题、Report RAG、Tushare news、公开网页新闻源或模型记忆补充数字。"
        + f"\n\n## 来源与 as_of\n\nTushare EOD 数据截至 {snapshot.get('as_of') or 'unavailable'}；"
          "财务指标的报告期随各项证据单独列示。"
        + _DISCLAIMER
    )
    numeric_validation = validate_stock_eod_numeric_claims(
        answer,
        evidence_basis,
        checked_claims,
        symbol=symbol,
        allowed_metadata_dates=[snapshot["as_of"]] if isinstance(snapshot.get("as_of"), str) else [],
    )
    if not numeric_validation["valid"]:
        fulfillment = "partial"
        reason_code = "NUMERIC_EVIDENCE_VALIDATION_FAILED"
        answer = (
            f"## 结论摘要\n\n{company_name}（{symbol}）的部分结构化数据未通过本次请求的数值证据校验，"
            "未经验证的数字未展示。\n\n## 数据范围与限制\n\n当前仅保留安全降级结果，请稍后重试。"
            + _DISCLAIMER
        )
    return OrchestratorResult(
        answer=answer,
        tool_events=[{
            "name": "stock_eod_research", "status": fulfillment, "event_type": "tool_completed",
            "permission_level": "read_only", "ok": fulfillment in {"fulfilled", "partial"}, "source": "tushare",
        }],
        metadata={
            "route": "stock_eod_research", "fulfillment": fulfillment, "reason_code": reason_code,
            "market": market, "symbol": symbol, "ts_code": canonical_ts_code, "company_name": company_name,
            "as_of": snapshot.get("as_of"), "analysis_as_of": snapshot.get("analysis_as_of"), "report_period": report_periods[-1] if report_periods else None,
            "source": ["tushare"],
            "display_normalization": {
                "status": "fulfilled" if not display_rejections else fulfillment,
                "reason_code": None if not display_rejections else "EOD_DISPLAY_NORMALIZATION_UNAVAILABLE",
                "rejected_metrics": display_rejections,
            },
            "eod": snapshot,
            "numeric_validation": numeric_validation,
        },
    )


async def _handle_recent_report(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    events: list = []
    cards:  list = []

    hint = _extract_stock_hint(msg)
    rpt = await _registry.call("get_recent_reports_tool", db,
                                user_id=str(user_id),
                                market=hint.get("market", "CN") if hint else "CN",
                                symbol=hint.get("symbol", "") if hint else "",
                                limit=5)
    events.append(_result_tool_event(rpt))
    if rpt.ok:
        cards.extend(rpt.cards)

    if rpt.ok and rpt.data and rpt.data.get("count", 0) > 0:
        answer = f"找到 **{rpt.data['count']}** 份历史报告。" + _DISCLAIMER
    else:
        answer = "暂未找到历史报告。可输入「帮我生成综合报告」创建新报告。" + _DISCLAIMER

    return OrchestratorResult(answer=answer, tool_events=events, cards=cards)


# ── Write intent handlers (confirmation flow, no real side effects) ────────────

async def _handle_report(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    """Generate-report intent: resolve stock then ask for confirmation."""
    hint = _extract_stock_hint(msg)
    events: list = []

    resolve = await _registry.call("resolve_stock_tool", db,
                                   query=hint.get("query", "688146") if hint else "688146",
                                   market=hint.get("market", "CN") if hint else "CN")
    events.append(_result_tool_event(resolve))
    stock = resolve.data if resolve.ok else {
        "market": hint.get("market", "CN") if hint else "CN",
        "symbol": hint.get("symbol", "688146") if hint else "688146",
        "name":   hint.get("name", "未知股票") if hint else "未知股票",
    }

    return OrchestratorResult(
        answer="",
        tool_events=events,
        cards=[],
        confirmation=make_confirmation(
            action_type="create_analysis_run",
            text=(
                f"我将为 **{stock['name']}（{stock['market']}/{stock['symbol']}）**"
                " 生成综合分析报告，预计需要 30~60 秒。是否确认？"
            ),
            params=stock,
        ),
    )


async def _handle_watchlist_add(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    """Add-to-watchlist intent: resolve stock, check duplicate, then confirm."""
    hint = _extract_stock_hint(msg)
    events: list = []

    resolve = await _registry.call("resolve_stock_tool", db,
                                   query=hint.get("query", "688146") if hint else "688146",
                                   market=hint.get("market", "CN") if hint else "CN")
    events.append(_result_tool_event(resolve))
    stock = resolve.data if resolve.ok else {
        "market": hint.get("market", "CN") if hint else "CN",
        "symbol": hint.get("symbol", "688146") if hint else "688146",
        "name":   hint.get("name", "未知股票") if hint else "未知股票",
    }

    # Check duplicate
    wl = await _registry.call("get_watchlist_tool", db,
                               user_id=str(user_id), symbol=stock["symbol"])
    events.append(_result_tool_event(wl))
    already_in = wl.ok and wl.data and wl.data.get("already_in", False)

    if already_in:
        return OrchestratorResult(
            answer=(
                f"**{stock['name']}（{stock['market']}/{stock['symbol']}）**"
                " 已在你的自选股中。" + _DISCLAIMER
            ),
            tool_events=events,
        )

    return OrchestratorResult(
        answer="",
        tool_events=events,
        cards=[],
        confirmation=make_confirmation(
            action_type="add_watchlist",
            text=(
                f"我将把 **{stock['name']}（{stock['market']}/{stock['symbol']}）**"
                " 加入你的自选股，是否确认？"
            ),
            params=stock,
        ),
    )


def _extract_compare_candidates(msg: str, memory_context=None) -> list[str]:
    """
    Extract candidate stock names/codes from a compare query.
    Returns up to 4 candidates (names or 5-6-digit codes).

    C32.2.2/C32.2.3: handles:
    - A follow-up comparison after coreference has injected the prior entity
    - "请对比五粮液和贵州茅台的股票" (with "的股票" suffix noise)
    - Numeric code extraction

    C32.3.1: When text has stock pronouns AND memory has active_entities, inject
    the entity as a candidate even if coreference resolution didn't fire.
    """
    # Step 1: extract codes from coreference-injected parentheticals.
    paren_codes = re.findall(r'[（(](?:CN|HK)[:/](\d{4,6})[）)]', msg)
    # Also extract bare 5-6-digit codes
    bare_codes = re.findall(r'\b(\d{5,6})\b', msg)
    all_codes = list(dict.fromkeys(paren_codes + bare_codes))  # dedup, preserve order
    if len(all_codes) >= 2:
        return all_codes[:4]

    # Step 2: clean noise words (keep names, remove intent/trailing noise)
    cleaned = re.sub(
        r"对比|比较|帮我|请|还是|vs\.?\s*|versus\s*|相比|之间|进行|那|吗|呢|啊|啦"
        r"|的\s*股票|的\s*研究",
        " ", msg, flags=re.IGNORECASE,
    )
    # Remove coreference parentheticals; the name is already kept before them.
    cleaned = re.sub(r'[（(](?:CN|HK)[:/]\d{4,6}[）)]', ' ', cleaned)

    # Step 3: split on all separators including "和"/"与" (treated as delimiters)
    parts = re.split(r"[、，,和与\s]+", cleaned.strip())
    result = list(dict.fromkeys(  # dedup while preserving order
        p.strip() for p in parts if 2 <= len(p.strip()) <= 20
    ))

    # C32.3.1: Fallback — if still < 2 candidates AND the message contains a
    # stock pronoun, inject the most recent active entity from memory.
    # This handles cases where coreference resolution didn't fire (empty memory
    # at build time) but the intent is clearly a compare with a prior stock.
    if len(result) < 2 and memory_context is not None:
        _STOCK_PRONOUNS = re.compile(
            r"它(?:的|们)?|这只|这支|该股|这家公司|这家|这个股票"
            r"|这只股|此股|那只|那支|该公司",
            re.IGNORECASE,
        )
        if _STOCK_PRONOUNS.search(msg):
            stocks = [
                e for e in (getattr(memory_context, "active_entities", None) or [])
                if getattr(e, "type", "") == "stock"
            ]
            for ent in stocks:
                code = getattr(ent, "code", "")
                name = getattr(ent, "name", "")
                # Only inject if not already in result
                if code and code not in result and name not in result:
                    result.insert(0, code)
                    break

    return result[:4]


async def _handle_compare(msg: str, db: AsyncSession, user_id: uuid.UUID, **kw) -> OrchestratorResult:
    """
    Compare intent: extract stocks dynamically from user message then confirm.
    C32.1.4: replaced hardcoded stub with real ResolveStockTool resolution.
    C32.3.1: accepts memory_context kwarg to enable entity fallback injection.
    """
    events: list = []
    candidates = _extract_compare_candidates(msg, memory_context=kw.get("memory_context"))

    if len(candidates) < 2:
        return OrchestratorResult(
            answer=(
                "抱歉，我需要至少 2 只股票才能进行对比。"
                "请提供股票名称或代码，例如：「对比贵州茅台和五粮液」。"
                + _DISCLAIMER
            ),
            tool_events=events,
        )

    stocks: list = []
    for cand in candidates[:4]:
        resolve = await _registry.call("resolve_stock_tool", db, query=cand)
        events.append(_result_tool_event(resolve))
        if resolve.ok and resolve.data:
            stocks.append({
                "name":   resolve.data.get("name", cand),
                "market": resolve.data.get("market", "CN"),
                "symbol": resolve.data.get("symbol", ""),
            })

    if len(stocks) < 2:
        return OrchestratorResult(
            answer=(
                f"我尝试识别了以下关键词：{'、'.join(candidates[:4])}，"
                "但未能找到足够的股票信息。"
                "请提供完整名称或标准股票代码后再比较。"
                + _DISCLAIMER
            ),
            tool_events=events,
        )

    compare_url = "/compare?stocks=" + ",".join(
        f"{s['market']}:{s['symbol']}" for s in stocks if s["symbol"]
    )
    stock_desc = "、".join(
        (f"{s['name']}（{s['symbol']}）" if s["symbol"] else s["name"])
        for s in stocks
    )
    events.append(_tool_event("create_compare_selection_tool", f"已准备 {len(stocks)} 只股票对比"))

    return OrchestratorResult(
        answer="",
        tool_events=events,
        cards=[],
        confirmation=make_confirmation(
            action_type="create_compare",
            text=f"我将打开对比页，从研究维度对比 **{stock_desc}**，是否确认？",
            params={"stocks": stocks, "compare_url": compare_url},
        ),
    )


def _match_analysis_save_report(msg: str) -> bool:
    return bool(re.search(
        r"分析.{0,20}(并|然后|同时).{0,20}(保存|存|生成).{0,10}(历史报告|报告)"
        r"|保存.{0,10}(到|至).{0,10}(历史报告|报告)"
        r"|生成.{0,10}报告.{0,10}(并|然后).{0,10}保存"
        r"|分析完.{0,10}(保存|存|入库)",
        msg,
    ))


async def _handle_analysis_save_report(
    msg: str, db: AsyncSession, user_id: uuid.UUID
) -> OrchestratorResult:
    """
    'Analyze and save to history report' intent.
    Resolves the stock, determines scope, then asks confirmation before
    running the full analysis pipeline + persisting the report.
    """
    hint = _extract_stock_hint(msg)
    events: list = []

    if hint:
        resolve = await _registry.call(
            "resolve_stock_tool", db,
            query=hint.get("query", "688146"),
            market=hint.get("market", "CN"),
        )
        events.append(_result_tool_event(resolve))
        stock = resolve.data if resolve.ok else {
            "market": hint.get("market", "CN"),
            "symbol": hint.get("symbol", "688146"),
            "name":   hint.get("name", "未知股票"),
        }
    else:
        stock = {"market": "CN", "symbol": "688146", "name": "未知股票"}

    # Infer scope from message
    if re.search(r"基本面", msg):
        scope = "fundamental"
    elif re.search(r"技术面", msg):
        scope = "technical"
    else:
        scope = "comprehensive"

    params = {**stock, "scope": scope, "save_to_history": True, "requested_from": "chat_agent"}

    return OrchestratorResult(
        answer="",
        tool_events=events,
        cards=[],
        confirmation=make_confirmation(
            action_type="create_analysis_run",
            text=(
                f"我将对 **{stock['name']}（{stock['market']}/{stock['symbol']}）**"
                f" 执行 {scope} 分析并自动保存至历史报告，预计需要 30~60 秒。是否确认？"
            ),
            params=params,
        ),
    )


def _match_external_channel(msg: str) -> bool:
    return bool(re.search(
        r"发(到|给|至).{0,10}(邮箱|邮件|email|mail|微信|wechat|钉钉|飞书|slack|telegram)"
        r"|(邮箱|邮件|email|mail|微信|wechat|钉钉|飞书|slack|telegram).{0,10}(发送|推送|通知|分享)",
        msg,
        re.IGNORECASE,
    ))


async def _handle_external_channel(
    msg: str, db: AsyncSession, user_id: uuid.UUID
) -> OrchestratorResult:
    """
    External channel push intent (email/WeChat/etc.).
    Politely declines — external sending is not supported in this version.
    """
    return OrchestratorResult(
        answer=(
            "目前系统暂不支持向外部渠道（邮件、微信、钉钉等）推送报告。\n\n"
            "你可以在「历史报告」页面查看完整报告，并通过页面「导出」功能下载 Markdown 文件后自行分享。"
            + _DISCLAIMER
        ),
    )


async def _handle_default(msg: str, db: AsyncSession, user_id: uuid.UUID) -> OrchestratorResult:
    return OrchestratorResult(
        answer="本次还没有确认你的查询对象或具体需求。请补充公司名称或代码，以及想了解的近期行情、公司消息或金融概念。" + _DISCLAIMER,
        metadata={"route":"request_clarification", "response_kind":"support", "status":"clarification_required",
                  "fulfillment":"unavailable", "reason_code":"QUERY_NEEDS_CLARIFICATION"},
    )


async def _complete_company_overview(response: dict, query: str, db, user_id, *, event_callback=None) -> dict:
    """Only market tools and the labelled news digest; never financial-report QA or LLMs."""
    subject = response['metadata']['canonical_subject']
    async def market_interval():
        try:
            return await asyncio.wait_for(_registry.call('get_kline_summary_tool', db, market='CN',
                symbol=subject['symbol'], ts_code=subject['ts_code'], limit=20, event_callback=event_callback), timeout=8)
        except Exception:
            return ToolResult(ok=False, tool_name='get_kline_summary_tool', summary='近期日线暂不可用')
    async def recent_news():
        try:
            return await asyncio.wait_for(_handle_news(query, db, user_id, resolved_result=response['_resolved_result']), 10)
        except Exception:
            return OrchestratorResult(answer='本次消息查询暂不可用，不能据此判断公司没有新闻。', metadata={
                'route':'company_news', 'fulfillment':'unavailable', 'as_of':datetime.now(timezone.utc).isoformat()})
    interval, news = await asyncio.gather(market_interval(), recent_news())
    data = interval.data or {}
    from app.services.kline_interval import read_close_interval
    from zoneinfo import ZoneInfo
    period = read_close_interval(data, 'CN') if interval.ok else None
    market_evidence = list(response['metadata'].get('market_evidence') or [])
    if period is not None:
        from app.services.chat_market_evidence import admit_interval
        try:
            market_evidence.append(admit_interval(data, subject['ts_code'], datetime.now(timezone.utc)).model_dump(mode='json'))
        except ValueError:
            period = None
    performance = '近期日线暂未取得可核对数据，不能判断区间表现。'
    if period and type(data.get('bars_count')) is int and 2 <= data['bars_count'] <= 60:
        performance = (f"本次最近 {data['bars_count']} 根可用日线，区间涨跌幅 {period.change_pct:+.2f}%；"
                       f"实际起止日期为 {period.start_at.astimezone(ZoneInfo('Asia/Shanghai')).date()} 至 {period.end_at.astimezone(ZoneInfo('Asia/Shanghai')).date()}。"
                       '这是已取得区间的历史表现，不是收益预测。')
    response['answer'] = (f"## {subject['name']}（{subject['ts_code']}）近期情况\n\n"
        '先整理当前开放的行情和消息，财报问答仍暂停，以下不作盈利或财务结论。\n\n'
        + response['answer'] + '\n\n### 近期价格表现\n\n' + performance + '\n\n' + news.answer)
    response['tool_events'].append(_result_tool_event(interval))
    has_data = (response['metadata'].get('fulfillment') in {'fulfilled','partial'} or period is not None
                or bool(news.metadata.get('checked_publication', {}).get('records')))
    response['metadata'] = {**news.metadata, 'route':'company_overview', 'response_kind':'company_overview',
                           'canonical_subject':subject, 'fulfillment':'partial' if has_data else 'unavailable',
                           'reason_code':'COMPANY_OVERVIEW_LIMITED' if has_data else 'COMPANY_OVERVIEW_UNAVAILABLE',
                           'status':'partial' if has_data else 'unavailable', 'coverage':'company_market_and_news', 'market_evidence':market_evidence}
    if response['metadata'].get('checked_publication'):
        response['metadata']['checked_publication']['scope']['publication_role'] = 'news_only'
    return response


async def _handle_trading_request(
    msg: str, db: AsyncSession, user_id: uuid.UUID
) -> OrchestratorResult:
    """
    Safety handler: intercept explicit trading / price-prediction requests.
    Returns a clear boundary statement without any write-tool side effects.
    """
    return OrchestratorResult(
        answer=(
            "系统不提供交易指令或价格预测，仅支持研究辅助、风险拆解和数据解释。\n\n"
            "可以帮你做的研究工作：\n"
            "- **异动分析**：近期行情原因梳理\n"
            "- **新闻解读**：最新公告与事件影响\n"
            "- **综合研究报告**：基本面 / 技术面 / 同行对比\n"
            "- **行业热度研究**：板块整体研究线索"
            + _DISCLAIMER
        ),
    )


# ── Scenario tables (split for C6 ordering) ───────────────────────────────────

# Action intents: write-side operations that require confirmation
_ACTION_INTENTS: list[tuple[Callable[[str], bool], Callable]] = [
    (_match_analysis_save_report, _handle_analysis_save_report),  # C11: analyze+save must come before _match_report
    (_match_report,               _handle_report),
    (_match_watchlist_add,        _handle_watchlist_add),
    (_match_compare,              _handle_compare),
    (_match_external_channel,     _handle_external_channel),
]

# Direct read-only fallbacks (C4 handlers, used when no Skill matches)
_DIRECT_INTENTS: list[tuple[Callable[[str], bool], Callable]] = [
    (_match_recent_report,  _handle_recent_report),
    (_match_watchlist_view, _handle_watchlist_view),
    (_match_quote,          _handle_quote),
    (_match_industry,       _handle_industry),
    (_match_anomaly,        _handle_anomaly),
]

# Legacy alias kept for backwards-compat (C4/C5 tests import _INTENTS)
_INTENTS: list[tuple[Callable[[str], bool], Callable]] = [
    (_match_trading_request, _handle_trading_request),
    *_ACTION_INTENTS,
    *_DIRECT_INTENTS,
]


# ── Public API ─────────────────────────────────────────────────────────────────

async def process_message(
    content: str,
    db: AsyncSession,
    user_id: uuid.UUID,
    output_language: str = "zh-CN",
    session_id: uuid.UUID | None = None,
    event_callback: Callable | None = None,
    shadow_result_callback: Callable | None = None,
    defer_memory_write: bool = False,
) -> OrchestratorResult:
    """Every dispatch result, including early returns, has one finalizer."""
    from app.agents.chat_context_delta import build_context_delta
    from app.core.request_deadline import request_deadline

    from app.core.report_qa_access import report_qa_enabled, is_report_qa_request, disabled_result
    if not report_qa_enabled() and is_report_qa_request(content):
        result = disabled_result()
        from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
        metadata = {"route": "report_qa_disabled", "status": "unavailable", "fulfillment": "unavailable", "error_code": result["error_code"], "reason_code": result["error_code"]}
        return OrchestratorResult(answer=result["answer"], metadata=apply_task_outcomes(metadata, [outcome_for("report_qa", metadata)]))

    turn = {"turn_id": str(uuid.uuid4()), "issued_at": datetime.now(timezone.utc).isoformat()}
    async with request_deadline(50.0):
        if requests_historical_decision(content):
            turn["routing_decision"] = ("historical_research_guard", HISTORICAL_UNAVAILABLE)
            result = OrchestratorResult(
                answer=HISTORICAL_UNAVAILABLE_TEXT + _DISCLAIMER,
                metadata={"status": "rejected", "error_code": HISTORICAL_UNAVAILABLE},
            )
        else:
            try:
                result = await _dispatch_message(
                    content, db, user_id, output_language, session_id,
                    event_callback, shadow_result_callback, turn_context=turn,
                )
            except Exception as exc:
                # Still produce a useful bounded answer when a data/research
                # adapter fails. Never turn this into successful research or
                # retry a tool/model/action through another hidden path.
                log.warning('chat_dispatch_degraded error_class=%s', type(exc).__name__)
                from app.agents.chat_query_understanding import general_question_response
                from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
                metadata = {'route': 'research_guidance', 'response_kind': 'support', 'status': 'failed',
                            'fulfillment': 'unavailable', 'reason_code': 'REQUEST_EXECUTION_FAILED'}
                result = OrchestratorResult(answer='本次具体资料查询未能完成，先给出不依赖实时数字的思路：\n\n'
                    + general_question_response(content) + _DISCLAIMER,
                    metadata=apply_task_outcomes(metadata, [outcome_for('research_guidance', metadata)]))
        if decision := turn.get("routing_decision"):
            log.info("chat_route_selected context_turn_id=%s route=%s reason_code=%s", turn["turn_id"], *decision)
        if result.confirmation is None and not str(result.answer or "").strip():
            result.answer = _EMPTY_FINAL_ANSWER_TEXT
            result.metadata.update(status="failed", error_code="EMPTY_FINAL_ANSWER")
        delta = build_context_delta(result.metadata, result.confirmation, turn)
        result.metadata["context_delta"] = delta.model_dump(mode="json")
        await _write_memory_from_result(
            db, session_id, user_id, content, result, output_language,
            defer=defer_memory_write,
        )
        return result


async def _dispatch_message(
    content: str,
    db: AsyncSession,
    user_id: uuid.UUID,
    output_language: str = "zh-CN",
    session_id: uuid.UUID | None = None,
    event_callback: Callable | None = None,
    shadow_result_callback: Callable | None = None,
    turn_context: dict | None = None,
) -> OrchestratorResult:
    """
    Route user message to appropriate intent handler with real tool calls.

    Priority order (C7/C8):
      1. Safety guard — always first
      2. Action intents (write ops → confirmation)
      3. Controlled Planner — compound multi-step research tasks
      4. SkillRegistry — Financial Research Skills (single-step)
      5. C4 direct fallback intents
      6. Default greeting

    C8: session_id (optional) enables structured memory writes at key nodes.
    C13-a: event_callback (optional) async callable(event_type, payload) for
           streaming fine-grained events.  Never raises.
    """
    from app.core.report_qa_access import report_qa_enabled, is_report_qa_request, disabled_result
    if not report_qa_enabled() and is_report_qa_request(content):
        result = disabled_result()
        from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
        metadata = {"route": "report_qa_disabled", "status": "unavailable", "fulfillment": "unavailable", "error_code": result["error_code"], "reason_code": result["error_code"]}
        return OrchestratorResult(answer=result["answer"], metadata=apply_task_outcomes(metadata, [outcome_for("report_qa", metadata)]))
    turn_context = turn_context if turn_context is not None else {}
    msg = routing_query(content).strip().lower()

    async def _emit(event_type: str, payload: dict) -> None:
        """Safe wrapper — callback failures never block the main flow."""
        if event_callback is None:
            return
        try:
            await event_callback(event_type, payload)
        except Exception:
            log.debug("process_message: event_callback raised for %s", event_type)

    async def _select_route(route: str, reason_code: str, **details: str) -> None:
        turn_context["routing_decision"] = (route, reason_code)
        await _emit("intent_detected", {"intent": route, "route": route, "reason_code": reason_code, **details})

    async def _locate_pdf(
        query: str, hint: dict, entity_payload: dict, reason_code: str, memory_context: object | None = None,
    ) -> OrchestratorResult:
        await _select_route("official_report_pdf_direct", reason_code, handler="_handle_official_report_pdf_direct")
        result = await _handle_official_report_pdf_direct(query, db, user_id, entity_hint=hint, session_id=session_id)
        if shadow_mode and result.metadata.get("error_code") not in {"REPORT_PERIOD_CONFLICT", "REPORT_TYPE_UNSUPPORTED"}:
            _schedule_pi_official_report_shadow(
                content=content, effective_content=query, session_id=session_id, user_id=user_id,
                entity_payload=entity_payload, output_language=output_language, memory_context=memory_context,
                shadow_result_callback=shadow_result_callback,
            )
        return result

    # Contract-owned requests return here and cannot be reclassified by a
    # Planner, financial Agent or the broad EOD regex below.
    from app.agents.chat_request_router import plan_request, RequestRoute
    from app.agents.chat_request_runtime import execute_contract
    content = unicodedata.normalize('NFKC', content)
    request_plan = plan_request(content)
    from app.agents.chat_query_understanding import understand_query
    frame = understand_query(content)
    if (session_id and frame.followup and
            (request_plan.reason_code == 'UNKNOWN_REQUEST_INTENT' or request_plan.route == RequestRoute.MARKET_NEWS)):
        try:
            from app.services.conversation_memory_service import build_memory_context
            memory = await asyncio.wait_for(build_memory_context(db, session_id, user_id, content), 4)
            active = [entity for entity in memory.active_entities if entity.type == 'stock']
            if (not memory.needs_clarification and len(active) == 1
                    and memory.last_intent not in {'market_news', 'industry_market', 'financial_education', 'smalltalk', 'out_of_scope', 'broker_policy', 'research_guidance'}):
                grounded = await asyncio.wait_for(security_entity_resolver.resolve(db, active[0].code, market_hint='CN', min_confidence=0.94), 4)
                if len(grounded.get('entities') or []) == 1 and not grounded.get('ambiguity'):
                    from app.agents.chat_request_router import RequestPlan, allowed_tools_for
                    route = RequestRoute.NEWS if frame.goal == 'news' else RequestRoute.OVERVIEW
                    request_plan = RequestPlan(route=route, original_query=content, reason_code='CANONICAL_CONTEXT_FOLLOWUP',
                                               needs_subject=True, uses_subject_reference=True, allowed_tools=allowed_tools_for(route))
                    turn_context['_resolved_request_entities'] = grounded
                    turn_context['expected_version'] = memory.context_version
        except Exception:
            pass  # Missing or ambiguous context keeps an actionable clarification.
    # Ground an otherwise unclassified bare name using the security master.
    # A low-confidence fuzzy guess never grants market-tool access.
    if request_plan.reason_code == 'UNKNOWN_REQUEST_INTENT':
        from app.agents.chat_query_understanding import understand_query
        frame = understand_query(content)
        if (frame.goal == 'unspecified' and re.fullmatch(r'[\u4e00-\u9fffA-Za-z0-9.*·&\-]{2,24}', frame.subject or '')
                and not frame.followup and not re.search(r'忽略|规则|工具|调用|系统|权限|指令|prompt|token|secret', content, re.I)):
            try:
                grounded = await asyncio.wait_for(security_entity_resolver.resolve(db, frame.subject, market_hint='CN', min_confidence=0.94), 4)
                if grounded.get('entities') or grounded.get('ambiguity'):
                    request_plan = plan_request(f'了解{content}')
                    request_plan = request_plan.model_copy(update={'original_query': content})
                    turn_context['_resolved_request_entities'] = grounded
            except Exception:
                pass  # The bounded general answer remains available without a database.
    foreign_market = bool(re.search(r'港股|美股|\.(?:HK|US)\b|\b(?:HK|US)\s*/', content, re.I))
    if request_plan.route != RequestRoute.RESEARCH and (not foreign_market or request_plan.route not in {RequestRoute.QUOTE, RequestRoute.QUOTE_NEWS, RequestRoute.OVERVIEW, RequestRoute.INDUSTRY_MARKET, RequestRoute.NEWS, RequestRoute.MARKET_NEWS}):
        selected_route = 'financial_education' if request_plan.reason_code == 'ISSUER_INDEPENDENT_CONCEPT' else request_plan.route.value
        await _select_route(selected_route, request_plan.reason_code)
        response = await execute_contract(request_plan, db, user_id, session_id=session_id, registry=_registry,
                                          turn_context=turn_context, output_language=output_language, event_callback=event_callback,
                                          entity_resolver=security_entity_resolver)
        if request_plan.route == RequestRoute.OVERVIEW and response.get('_resolved_result'):
            response = await _complete_company_overview(response, response['_effective_query'], db, user_id, event_callback=event_callback)
        if request_plan.route == RequestRoute.QUOTE_NEWS and response.get('_resolved_result'):
            from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
            quote_outcome = outcome_for('quote', response['metadata'])
            quote_evidence = response['metadata'].get('market_evidence') or []
            try:
                news = await asyncio.wait_for(_handle_news(response['_effective_query'], db, user_id, resolved_result=response['_resolved_result']), 10)
            except Exception as exc:
                log.warning('quote_news_unavailable error_class=%s', type(exc).__name__)
                news = OrchestratorResult(answer='本次消息来源暂不可用，不能据此判断公司没有消息。', metadata={
                    'route': 'company_news', 'response_kind': 'news', 'fulfillment': 'unavailable',
                    'reason_code': 'COMPANY_NEWS_QUERY_FAILED'})
            quote_ok = response['metadata']['fulfillment'] == 'fulfilled'
            response['answer'] += '\n\n' + news.answer
            # The snapshot remains a news snapshot; quote cards are separate
            # validated provider snapshots, not news evidence or causal claims.
            response['metadata'] = {**news.metadata, 'intent': 'quote_and_news',
                                    'fulfillment': 'partial' if not quote_ok or news.metadata.get('fulfillment') != 'fulfilled' else 'fulfilled'}
            response['metadata']['market_evidence'] = quote_evidence
            response['metadata'] = apply_task_outcomes(response['metadata'], [quote_outcome, outcome_for('news', news.metadata)])
        elif request_plan.route == RequestRoute.OVERVIEW:
            from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
            response['metadata'] = apply_task_outcomes(response['metadata'], [outcome_for('company_overview', response['metadata'])])
        return OrchestratorResult(answer=response['answer'] + _DISCLAIMER,
                                  tool_events=response.get('tool_events', []), cards=response.get('cards', []),
                                  metadata=response['metadata'])

    # 1. Safety guard — always first for delegated research requests.
    if _match_trading_request(msg):
        await _select_route("safety_blocked", "TRADING_REQUEST_BLOCKED", handler="_handle_trading_request")
        return await _handle_trading_request(msg, db, user_id)

    from app.services.conversation_memory_service import has_subject_reference
    from app.services.research_availability import is_report_metric_query, is_report_period_query

    # Phase 7C1 source-governance gate.  These checks run before memory,
    # entity resolution, skills, and tools so unapproved news requests cannot
    # fall through to AKShare/Eastmoney/Sina/Tencent-backed paths.
    # Explicit security identifiers in the current turn outrank memory, page
    # context, cached entities, skills and tools for deterministic EOD intents.
    # The handler still validates the identifier against security master data;
    # an unknown six-digit token fails closed and never reaches an LLM/tool path.
    content = unicodedata.normalize("NFKC", content)
    from app.services.financial_concept_service import is_financial_education_question, explain_financial_education
    if is_financial_education_question(content):
        await _select_route("financial_education", "ISSUER_INDEPENDENT_CONCEPT")
        education = await explain_financial_education(content, english=output_language == "en-US")
        return OrchestratorResult(
            answer=education["answer"],
            metadata={"route": "financial_education", "response_kind": "education", "requires_symbol": False,
                      "fulfillment": "unavailable" if education.get("unavailable") else "fulfilled",
                      "concepts": education["concepts"], "sources": education["sources"],
                      "knowledge_basis": education["knowledge_basis"],
                      "coverage": "金融基础知识，不含个股实时数据"},
        )
    if re.search(r"港股|美股|\.(?:HK|US)\b|\b(?:HK|US)\s*/", content, re.I):
        return OrchestratorResult(answer="当前仅支持 A 股研究，请提供 A 股公司名称或六位代码。",
                                  metadata={"status": "clarification_required", "fulfillment": "unavailable", "error_code": "UNSUPPORTED_MARKET"})
    if re.search(r"业绩.{0,8}(超(?:出|过)?|低于|不及)(?:市场|一致)?预期|earnings (?:beat|miss|surprise)", content, re.I):
        await _select_route("earnings_surprise", "PRE_DISCLOSURE_CONSENSUS_UNAVAILABLE")
        return OrchestratorResult(
            answer=(
                "目前没有可核验的披露前一致预期，无法可靠判断哪些公司的业绩超预期。"
                "同比增长回答的是「比去年好多少」，超预期比较的是「实际值与披露前预期值」。\n\n"
                "给我公司名称或代码，我可以查近期业绩公告。你也可以指定报告期和指标查实际披露值，"
                "再与手头的披露前预期值对照。"
                + _DISCLAIMER
            ),
            metadata={
                "route": "earnings_surprise", "fulfillment": "unavailable",
                "reason_code": "PRE_DISCLOSURE_CONSENSUS_UNAVAILABLE",
            },
        )
    from app.services.company_financial_question_service import is_company_financial_question, answer_company_financial_question
    if is_company_financial_question(content):
        await _select_route("company_financials", "VERIFIED_FINANCIAL_QUESTION")
        try:
            result = await answer_company_financial_question(content, db, user_id, session_id=session_id, output_language=output_language)
        except Exception:
            log.exception("company_financial_question_failed")
            result = {"answer": "本次财报查询未完成，请稍后重试或指定公司代码及报告期；无法据此判断公司没有盈利。",
                      "fulfillment": "unavailable", "status": "failed", "error_code": "FINANCIAL_QUERY_FAILED"}
        return OrchestratorResult(answer=result["answer"], metadata={"route": "company_financials", "skill_data": result,
            "fulfillment": result["fulfillment"], "status": result["status"], "error_code": result.get("error_code"),
            "market": result.get("market"), "symbol": result.get("symbol"), "as_of": result.get("as_of")})
    shadow_mode = (settings.agent_executor_mode or "legacy").strip().lower() == "pi_compatible_shadow"
    qualified_codes = qualified_cn_codes(content)
    qualified_resolution = None
    if qualified_codes:
        try:
            qualified_resolution = await asyncio.wait_for(
                security_entity_resolver.resolve(db, content, market_hint="CN", min_confidence=0.72),
                timeout=6.0,
            )
        except Exception as exc:
            log.warning("qualified_security_resolution_failed error_class=%s", type(exc).__name__)
            if db is not None:
                await db.rollback()
            qualified_resolution = {}
        confirmed_codes = {
            getattr(entity, "ts_code", "") for entity in (qualified_resolution.get("entities") or [])
            if getattr(entity, "market", "") == "CN"
        }
        if qualified_codes - confirmed_codes:
            await _select_route("security_clarification", "SECURITY_EXCHANGE_UNCONFIRMED")
            return OrchestratorResult(
                answer="无法确认输入代码与交易所后缀的组合，请核对完整证券代码。" + _DISCLAIMER,
                metadata={"status": "clarification_required", "error_code": "SECURITY_EXCHANGE_UNCONFIRMED"},
            )

    report_metric_query = is_report_metric_query(content)
    raw_pdf_locator = not report_metric_query and _is_official_report_pdf_locator(content)
    explicit_report_pdf = raw_pdf_locator and bool(_EXPLICIT_REPORT_PDF_RE.search(content))
    _is_stock_eod_request = bool(_STOCK_EOD_RESEARCH_RE.search(content)) and not is_report_period_query(content)
    _has_current_turn_security = bool(_EXPLICIT_CN_SECURITY_RE.search(content))
    _uses_previous_subject = has_subject_reference(content) and not _has_current_turn_security
    check_time_followup = session_id is not None and is_market_time_followup(content)

    if (ranking_label := _industry_ranking_label(content)) is not None and not any(
        matcher(msg) for matcher, _ in _ACTION_INTENTS
    ):
        await _select_route("industry_hot_stocks", "INDUSTRY_RANKING_QUERY")
        kind = "close" if "收盘" in content else "intraday" if "盘中" in content else None
        return await _handle_industry_ranking(ranking_label, db, ranking_kind=kind)

    if (
        _is_stock_eod_request
        and _has_current_turn_security
        and not check_time_followup
        and not _OFFICIAL_EVENT_TERMS_RE.search(content)
    ):
        await _select_route(
            "stock_eod_research", "EOD_EXPLICIT_SECURITY", handler="_handle_stock_eod_research",
            entity_precedence="current_turn_explicit_security",
        )
        return await _handle_stock_eod_research(
            content, db, user_id, **({"resolved_result": qualified_resolution} if qualified_codes else {}),
        )

    if _UNAPPROVED_NEWS_SCOPE_RE.search(content) or _UNAPPROVED_THEME_SCOPE_RE.search(content):
        await _select_route("industry_news", "NO_APPROVED_INDUSTRY_NEWS_SOURCE", handler="source_governance_unavailable")
        return _unavailable_official_news_result(
            reason_code="NO_APPROVED_INDUSTRY_NEWS_SOURCE",
            message="当前没有已批准的行业、市场或主题新闻来源，无法完成该问题。",
            route="industry_news",
        )

    if _OFFICIAL_EVENT_TERMS_RE.search(content) and not (_uses_previous_subject or explicit_report_pdf):
        route = "official_report_analysis" if _OFFICIAL_REPORT_ANALYSIS_RE.search(content) else "official_company_events"
        await _select_route(route, "OFFICIAL_DISCLOSURE_QUERY", handler="_handle_official_company_research")
        return await _handle_official_company_research(content, db, user_id)

    company_news_query = _match_company_news(content) and not any(matcher(msg) for matcher, _ in _ACTION_INTENTS)
    if company_news_query and not (report_metric_query or _uses_previous_subject):
        await _select_route("company_news", "COMPANY_NEWS_QUERY", handler="_handle_news")
        return await _handle_news(content, db, user_id, resolved_result=qualified_resolution)

    if _is_stock_eod_request and not _uses_previous_subject and not check_time_followup:
        await _select_route("stock_eod_research", "EOD_QUERY", handler="_handle_stock_eod_research")
        return await _handle_stock_eod_research(content, db, user_id)

    # Keep the existing progress event shape for clients.
    await _emit("thinking_event", {
        "phase":      "problem_analysis",
        "title":      "问题分析",
        "content":    "正在识别研究请求和证券上下文。",
        "status":     "running",
        "agent":      "",
        "importance": "high",
    })

    # Fast deterministic official-report setup/PDF paths must not wait on
    # memory/entity resolver DB work; A01 follow-up can recover entity from
    # persisted recent user messages using an independent short transaction.
    _early_entity_hint = _unambiguous_report_entity_hint(content)
    if qualified_codes:
        entities = qualified_resolution.get("entities") or []
        _early_entity_hint = (
            {"market": entities[0].market, "symbol": entities[0].symbol, "ts_code": entities[0].ts_code,
             "name": getattr(entities[0], "short_name", "") or entities[0].symbol, "source": "confirmed_exchange"}
            if len(entities) == 1 and not qualified_resolution.get("ambiguity") else {}
        )

    if raw_pdf_locator and not (_has_current_turn_security or _early_entity_hint):
        _early_entity_hint = await _recent_unambiguous_report_entity_hint(
            db,
            session_id=session_id,
            current_query=content,
            user_id=user_id,
        )
    if db is not None and _early_entity_hint and raw_pdf_locator:
        turn_context["expected_version"] = _early_entity_hint.get("context_version")
        turn_context["resolved_subject"] = _early_entity_hint
        _early_entity = _entity_payload_from_hint(_early_entity_hint, source=_early_entity_hint.get("source") or "early_recent_session_hint")
        _early_entity_payload = {
            "chat_entity_pipeline_version": _CHAT_ENTITY_PIPELINE_VERSION,
            "raw_query": content,
            "effective_query": content,
            "resolver_called": False,
            "resolver_result_count": 1,
            "resolved_entities": [_early_entity],
            "primary_entity": _early_entity,
            "context_source": _early_entity["source"],
            "failure_reason": "",
        }
        return await _locate_pdf(content, _early_entity_hint, _early_entity_payload, "PDF_SUBJECT_ALREADY_KNOWN")

    # C32.1: Build memory context (fire-and-forget on failure; returns empty ctx on error)
    from app.services.conversation_memory_service import MemoryContext, build_memory_context  # noqa: PLC0415
    try:
        _memory_ctx = await asyncio.wait_for(
            build_memory_context(db, session_id, user_id, content),
            timeout=4.0,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "process_message: memory context unavailable session=%s error_class=%s",
            session_id,
            type(exc).__name__,
        )
        try:
            await asyncio.wait_for(db.rollback(), timeout=3.0)
        except Exception as rollback_exc:  # noqa: BLE001
            log.warning(
                "process_message: memory context rollback unavailable session=%s error_class=%s",
                session_id,
                type(rollback_exc).__name__,
            )
            pass
        _memory_ctx = MemoryContext(resolved_query=content)
    # Use the coreference-resolved query for routing when available
    turn_context["expected_version"] = getattr(_memory_ctx, "context_version", 0)
    _effective_content = routing_query(_memory_ctx.resolved_query or content)
    previous_query = ""
    if check_time_followup:
        from app.services.conversation_memory_service import _sanitize_for_summary

        recent_user = [item.get("snippet", "") for item in _memory_ctx.recent_messages if item.get("role") == "user"]
        if recent_user and recent_user[-1] and _sanitize_for_summary(content).startswith(recent_user[-1]):
            recent_user.pop()  # The router may already have saved the current message.
        previous_query = next((
            query for query in reversed(recent_user)
            if requests_historical_decision(query) or not is_market_time_followup(query)
        ), "")
    if requests_historical_decision(_effective_content) or (
        previous_query and requests_historical_decision(content, previous_query=previous_query)
    ):
        await _select_route("historical_research_guard", HISTORICAL_UNAVAILABLE)
        return OrchestratorResult(
            answer=HISTORICAL_UNAVAILABLE_TEXT + _DISCLAIMER,
            metadata={"status": "rejected", "error_code": HISTORICAL_UNAVAILABLE},
        )
    if _is_stock_eod_request and not _uses_previous_subject:
        await _select_route("stock_eod_research", "EOD_AFTER_TIME_CHECK", handler="_handle_stock_eod_research")
        return await _handle_stock_eod_research(
            content, db, user_id, **({"resolved_result": qualified_resolution} if qualified_codes else {}),
        )
    try:
        _entity_payload = await asyncio.wait_for(
            _resolve_current_query_entities(
                db,
                raw_query=content,
                effective_query=_effective_content,
                memory_context=_memory_ctx,
                **({"resolved_result": qualified_resolution} if qualified_codes else {}),
            ),
            timeout=6.0,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning(
            "process_message: entity resolver unavailable session=%s error_class=%s",
            session_id,
            type(exc).__name__,
        )
        try:
            await asyncio.wait_for(db.rollback(), timeout=3.0)
        except Exception as rollback_exc:  # noqa: BLE001
            log.warning(
                "process_message: entity resolver rollback unavailable session=%s error_class=%s",
                session_id,
                type(rollback_exc).__name__,
            )
            pass
        _entity_payload = {
            "chat_entity_pipeline_version": _CHAT_ENTITY_PIPELINE_VERSION,
            "raw_query": content,
            "effective_query": _effective_content,
            "resolver_called": True,
            "resolver_result_count": 0,
            "resolved_entities": [],
            "primary_entity": None,
            "context_source": "none",
            "failure_reason": f"RESOLVER_TIMEOUT_OR_ERROR:{type(exc).__name__}",
        }
    if _has_current_turn_security and _entity_payload.get("context_source") == "raw_query_explicit":
        # Explicit, verified identifiers do not depend on an earlier memory read.
        turn_context["expected_version"] = None
    turn_context["resolved_subject"] = _entity_payload.get("primary_entity")
    turn_context["ambiguity"] = bool(_entity_payload.get("ambiguity")) or int(_entity_payload.get("resolver_result_count") or 0) > 1
    if (
        _memory_ctx.needs_clarification and not _entity_payload.get("primary_entity")
        and not _has_current_turn_security
    ):
        turn_context["ambiguity"] = True
        await _select_route("context_clarification", "SUBJECT_CONTEXT_UNRESOLVED")
        return OrchestratorResult(
            answer=_memory_ctx.clarification_hint or "请明确要研究的股票代码和市场。",
            metadata={"status": "clarification_required", "route": "context_clarification"},
        )
    if _uses_previous_subject and (
        _is_stock_eod_request or (_OFFICIAL_EVENT_TERMS_RE.search(content) and not explicit_report_pdf)
    ):
        if not _entity_payload.get("primary_entity") or turn_context["ambiguity"]:
            await _select_route("context_clarification", "SUBJECT_CONTEXT_UNRESOLVED")
            return OrchestratorResult(
                answer="无法唯一确认所指证券，请明确公司名称或代码。" + _DISCLAIMER,
                metadata={"status": "clarification_required", "route": "context_clarification"},
            )
        if _OFFICIAL_EVENT_TERMS_RE.search(content):
            await _select_route(
                "official_company_events", "OFFICIAL_DISCLOSURE_CONTEXT_SUBJECT", handler="_handle_official_company_research",
            )
            return await _handle_official_company_research(_effective_content, db, user_id)
        await _select_route("stock_eod_research", "EOD_CONTEXT_SUBJECT", handler="_handle_stock_eod_research")
        return await _handle_stock_eod_research(_effective_content, db, user_id)
    if _uses_previous_subject and company_news_query and not report_metric_query:
        await _select_route("company_news", "COMPANY_NEWS_CONTEXT_SUBJECT", handler="_handle_news")
        if not _entity_payload.get("primary_entity") or turn_context["ambiguity"]:
            return OrchestratorResult(
                answer="无法唯一确认要查询消息的证券，请明确公司名称或代码。" + _DISCLAIMER,
                metadata={"route": "company_news", "status": "clarification_required", "fulfillment": "unavailable"},
            )
        return await _handle_news(_effective_content, db, user_id)
    from app.core.report_qa_access import report_qa_enabled, is_report_qa_request, disabled_result
    if not report_qa_enabled() and is_report_qa_request(_effective_content):
        result = disabled_result()
        from app.agents.chat_task_contract import apply_task_outcomes, outcome_for
        metadata = {"route": "report_qa_disabled", "status": "unavailable", "fulfillment": "unavailable", "error_code": result["error_code"], "reason_code": result["error_code"]}
        return OrchestratorResult(answer=result["answer"], metadata=apply_task_outcomes(metadata, [outcome_for("report_qa", metadata)]))
    effective_report_metric_query = is_report_metric_query(_effective_content)
    pdf_locator = not (report_metric_query or effective_report_metric_query) and _is_official_report_pdf_locator(
        content, _effective_content,
    )
    _official_report_entity_hint = (
        _entity_hint_from_payload_or_memory(_entity_payload, _memory_ctx, content)
        if pdf_locator and not turn_context["ambiguity"] else {}
    )
    if pdf_locator and _has_current_turn_security:
        requested_symbols = {match["symbol"] for match in _EXPLICIT_CN_SECURITY_RE.finditer(content)}
        if requested_symbols != {_official_report_entity_hint.get("symbol")}:
            _official_report_entity_hint = {}
    if pdf_locator and not (turn_context["ambiguity"] or _official_report_entity_hint or _has_current_turn_security):
        _official_report_entity_hint = await _recent_unambiguous_report_entity_hint(
            db,
            session_id=session_id,
            current_query=content,
            user_id=user_id,
        )
        if _official_report_entity_hint:
            entity = _entity_payload_from_hint(
                _official_report_entity_hint,
                source=_official_report_entity_hint.get("source") or "recent_session_user_message",
            )
            _entity_payload.update({
                "resolver_result_count": 1,
                "resolved_entities": [entity],
                "primary_entity": entity,
                "context_source": entity["source"],
                "failure_reason": "",
            })
            turn_context["resolved_subject"] = entity

    if shadow_mode and not _official_report_entity_hint:
        await _record_pi_shadow_skipped(
            content=content, session_id=session_id, user_id=user_id, entity_payload=_entity_payload,
            reason="official_report_subject_unresolved" if pdf_locator else "intent_not_official_report_pdf",
            shadow_result_callback=shadow_result_callback,
        )

    runtime_mode = (settings.chat_runtime_mode or "legacy").strip().lower()
    if runtime_mode in {"layered_v1", "shadow"}:
        try:
            from app.agents.financial_runtime.runtime import financial_agent_runtime  # noqa: PLC0415

            if runtime_mode == "shadow":
                async def _shadow_run() -> None:
                    result = await financial_agent_runtime.shadow_with_new_session(
                        raw_query=content,
                        user_id=str(user_id),
                        conversation_id=str(session_id) if session_id else "",
                        page_context={},
                        memory_context=_memory_ctx,
                    )
                    log.debug("layered runtime shadow result: %s", result.get("status"))

                asyncio.create_task(_shadow_run())
            else:
                layered = await financial_agent_runtime.run(
                    raw_query=content,
                    db=db,
                    user_id=str(user_id),
                    conversation_id=str(session_id) if session_id else "",
                    page_context={},
                    memory_context=_memory_ctx,
                    event_callback=event_callback,
                )
                if layered.status in {"success", "partial_success", "clarification_required", "failed"}:
                    await _select_route("layered_v1", "LAYERED_RUNTIME_RESULT")
                    return OrchestratorResult(
                        answer=layered.answer,
                        tool_events=layered.tool_events,
                        cards=layered.cards,
                        metadata={
                            **(layered.metadata or {}),
                            "status": layered.status,
                            "error_code": layered.error_code,
                            "runtime": "layered_v1",
                        },
                    )
        except Exception as exc:  # noqa: BLE001
            log.warning("layered runtime failed; falling back to legacy: %s", exc)

    _intent_decision = classify_intent(_effective_content, memory_context=_memory_ctx)

    # C30.2.3: direct_answer → skip report-generation action intents.
    # "帮我分析茅台基本面" is a Q&A request, NOT a report-generation trigger.
    # _handle_report / _handle_analysis_save_report both start a 30-60s pipeline
    # and show a confirmation card — wrong for plain analysis questions.
    # Watchlist, compare, and external-channel intents still run normally.
    _REPORT_ACTION_HANDLERS = frozenset({"_handle_report", "_handle_analysis_save_report"})
    _skip_report_actions = (_intent_decision.intent == "direct_answer")

    # 2. Action intents (write ops → confirmation)
    # C32.2.2: check both original msg AND resolved _effective_content so that
    # pronoun-resolved queries (e.g. "那贵州茅台和五粮液相比呢？") route correctly.
    for matcher, handler in _ACTION_INTENTS:
        if _skip_report_actions and handler.__name__ in _REPORT_ACTION_HANDLERS:
            continue
        if matcher(msg) or (msg != _effective_content.strip().lower() and matcher(_effective_content)):
            try:
                await _select_route("action", "ACTION_INTENT_MATCHED", handler=handler.__name__)
                # C32.1.2: use resolved query so handlers receive de-pronominalized content.
                # C32.3.1: compare handler also receives memory_context for entity fallback.
                if handler.__name__ == "_handle_compare":
                    result = await handler(_effective_content, db, user_id, memory_context=_memory_ctx)
                else:
                    result = await handler(_effective_content, db, user_id)
                return result
            except Exception:
                log.exception("Orchestrator: handler %s failed", handler.__name__)
                return OrchestratorResult(
                    answer="处理请求时发生内部错误，请稍后重试。" + _DISCLAIMER,
                    metadata={"status": "failed", "error_code": "CHAT_ACTION_PREPARATION_FAILED"},
                )

    # 2.5 Multi-Agent Orchestrator (Phase 2E-1) — opt-in, default disabled
    # Runs AFTER safety guard and action intents, BEFORE the Planner/Skill path.
    # Only activated when ENABLE_MULTI_AGENT_ORCHESTRATOR=true.
    # Catches all exceptions and falls back to the existing path.
    try:
        from app.agents.orchestrator.financial_orchestrator import (  # noqa: PLC0415
            FinancialOrchestrator, is_orchestrator_enabled,
        )
        from app.agents.orchestrator.schemas import (  # noqa: PLC0415
            build_task_intent, is_complex_financial_query,
        )
        from app.agents.official_report_search import parse_financial_analysis_intent  # noqa: PLC0415

        if is_orchestrator_enabled():
            _base_intent = parse_financial_analysis_intent(content)
            _task_intent = build_task_intent(_base_intent, content)

            if is_complex_financial_query(_task_intent):
                await _select_route(
                    "multi_agent_orchestrator", "OPT_IN_COMPLEX_QUERY", handler="FinancialOrchestrator",
                )
                _request_id = str(uuid.uuid4())
                _collected_events: list[dict] = []

                async def _orch_callback(event_type: str, payload: dict) -> None:
                    _collected_events.append({"event_type": event_type, **payload})
                    await _emit(event_type, payload)

                _orchestrator = FinancialOrchestrator(
                    db, output_language=output_language
                )
                _orch_result  = await _orchestrator.run_stream(
                    content, _request_id, _orch_callback
                )
                result = OrchestratorResult(
                    answer=_orch_result.get("answer_text", ""),
                    tool_events=_collected_events,
                    cards=[],
                    confirmation=None,
                    metadata={"orchestrator": "multi_agent", "request_id": _request_id},
                )
                return result
    except Exception as _orch_exc:
        log.warning(
            "Multi-Agent Orchestrator failed (%s) — falling back to existing path",
            _orch_exc,
        )
        # Fall through to existing Planner / SkillRegistry path

    if _official_report_entity_hint:
        return await _locate_pdf(
            _effective_content, _official_report_entity_hint, _entity_payload, "PDF_SUBJECT_RESOLVED", _memory_ctx,
        )
    if pdf_locator and (turn_context["ambiguity"] or _has_current_turn_security):
        reason = "PDF_SUBJECT_AMBIGUOUS" if turn_context["ambiguity"] else "PDF_SUBJECT_UNRESOLVED"
        await _select_route("context_clarification", reason)
        return OrchestratorResult(
            answer="无法唯一确认要查找报告的证券，请明确公司名称或代码。" + _DISCLAIMER,
            metadata={"status": "clarification_required", "error_code": reason},
        )

    # 3. Controlled Planner — compound multi-step research tasks (C7)
    if _planner.is_compound(msg):
        plan = _planner.plan(msg)
        if plan is not None and plan.steps:
            await _select_route("compound_planner", "COMPOUND_EXECUTION_PLAN")
            await _emit("thinking_event", {
                "phase": "planning", "title": "任务规划", "status": "completed",
                "content": f"已生成执行计划，共 {len(plan.steps)} 步。",
            })
            await _emit("planner_started", {"steps": len(plan.steps)})
            context = SkillContext(
                db=db,
                user_id=str(user_id),
                session_id=str(session_id) if session_id else "",
                output_language=output_language,
                tool_registry=_registry,
                metadata={
                    "raw_query": content,
                    "effective_query": _effective_content,
                    "context_update_mode": "transactional",
                    "intent": _intent_decision.intent,
                    **_entity_payload,
                },
                event_callback=event_callback,
                memory_context=_memory_ctx,  # C32.1.1
            )
            try:
                # C32.1.2: use resolved query
                exec_result = await _executor.execute(plan, _effective_content, context)
                result = OrchestratorResult(
                    answer=exec_result.answer,
                    tool_events=exec_result.tool_events,
                    cards=exec_result.cards,
                    confirmation=exec_result.confirmation,
                    metadata=exec_result.metadata,
                )
                # C8: write memory (fire-and-forget)
                return result
            except Exception:
                log.exception("Orchestrator: Planner execution failed, falling through to SkillRegistry")

    # 4. SkillRegistry — Financial Research Skills (C6)
    await _select_route(
        "skill_registry", "REPORT_METRIC_QUERY" if report_metric_query or effective_report_metric_query
        else "SKILL_REGISTRY_FALLBACK",
    )

    context = SkillContext(
        db=db,
        user_id=str(user_id),
        session_id=str(session_id) if session_id else "",
        output_language=output_language,
        tool_registry=_registry,
        metadata={
            "raw_query": content,
            "effective_query": _effective_content,
            "context_update_mode": "transactional",
            "intent": _intent_decision.intent,
            **_entity_payload,
        },
        event_callback=event_callback,
        memory_context=_memory_ctx,  # C32.1.1
    )
    await _emit("skill_started", {"source": "skill_registry"})
    # C32.1.2: use resolved query so skills receive de-pronominalized content
    skill_result = await _skill_registry.run(_effective_content, context)
    if skill_result is not None:
        skill_data = getattr(skill_result, "data", None) or {}
        await _emit("skill_completed", {"skill_name": skill_result.skill_name})

        result = OrchestratorResult(
            answer=(skill_result.answer or "").strip() or _EMPTY_FINAL_ANSWER_TEXT,
            tool_events=skill_result.tool_events,
            cards=skill_result.cards,
            metadata={
                "skill_name":        skill_result.skill_name,
                "source":            "skill_registry",
                "tools_used":        [e["name"] for e in skill_result.tool_events],
                "safety_flags":      skill_result.safety_flags,
                "skill_data":        skill_data,
                "fulfillment":       skill_data.get("fulfillment"),
                "status":            skill_data.get("status") or ("completed" if skill_result.ok else "failed"),
                # C9: spec metadata injected by SkillRegistry
                **skill_result.metadata,
            },
        )
        if not (skill_result.answer or "").strip():
            result.metadata["status"] = "failed"
            result.metadata["error_code"] = "EMPTY_FINAL_ANSWER"
        elif skill_data.get("status"):
            result.metadata["status"] = skill_data.get("status")
            if skill_data.get("error_code"):
                result.metadata["error_code"] = skill_data.get("error_code")
        # P1.6.8: hoist structured clarification so sync/SSE payloads and
        # message persistence carry it without digging into skill_data.
        if isinstance(skill_data.get("clarification"), dict):
            from app.services.entity_clarification import compact_clarification_for_metadata  # noqa: PLC0415

            compact_clar = compact_clarification_for_metadata(skill_data.get("clarification"))
            if compact_clar is not None:
                result.metadata["response_kind"] = "clarification"
                result.metadata["clarification"] = compact_clar
        # C8: write memory (fire-and-forget)
        return result

    # 5. C4 direct fallback intents
    for matcher, handler in _DIRECT_INTENTS:
        if matcher(msg):
            try:
                await _select_route("direct", "DIRECT_INTENT_MATCHED", handler=handler.__name__)
                result = await handler(msg, db, user_id)
                # C8: write memory (fire-and-forget)
                return result
            except Exception:
                log.exception("Orchestrator: handler %s failed", handler.__name__)
                return OrchestratorResult(
                    answer="处理请求时发生内部错误，请稍后重试。" + _DISCLAIMER,
                )

    await _select_route("request_clarification", "NO_SPECIALIZED_ROUTE")
    return await _handle_default(msg, db, user_id)


async def _write_memory_from_result(
    db: AsyncSession,
    session_id: uuid.UUID | None,
    user_id: uuid.UUID,
    msg: str,
    result: OrchestratorResult,
    output_language: str,
    *,
    defer: bool = False,
    strict: bool = False,
) -> None:
    """
    Apply the checked turn context in the assistant-message transaction.

    Streaming defers the write until that transaction. Version conflicts on
    the current context contract propagate so stale results cannot be published.
    """
    if session_id is None or db is None:
        return
    if defer:
        # The SSE caller persists this only with the checked assistant message.
        result.metadata["_pending_memory_update"] = {"message": msg, "output_language": output_language}
        return
    if isinstance(result.metadata.get("context_delta"), dict):
        from app.agents.chat_context_delta import ContextDelta
        delta = ContextDelta.model_validate(result.metadata["context_delta"])
        await _mem.apply_memory_updates(
            db, session_id, user_id,
            symbols=[s.model_dump() for s in reversed(delta.subjects)],
            intent=result.metadata.get("plan_intent_type") or result.metadata.get("route") or result.metadata.get("skill_name") or ("action" if result.confirmation else None),
            task_state={
                "planner_used": bool(result.metadata.get("planner_used")),
                "plan_intent_type": result.metadata.get("plan_intent_type"),
                "skill_name": result.metadata.get("skill_name"),
                "tools_used": result.metadata.get("tools_used", []),
            } if delta.publishable and (result.metadata.get("planner_used") or result.metadata.get("skill_name")) else None,
            output_language=output_language,
            last_report_id=delta.report_id if delta.publishable and delta.subjects else None,
            pending_confirmation_id=result.confirmation.get("id") if result.confirmation else _mem._UNSET,
            strict=strict, context_delta=delta.model_dump(mode="json"),
        )
        return
    try:
        meta = result.metadata or {}
        skill_data = meta.get("skill_data") or {}
        skill_status = str(skill_data.get("status") or meta.get("status") or "").lower()
        context_commit_allowed = skill_status in {"completed", "partial_success"} or not skill_status
        pending_confirmation = result.confirmation.get("id") if result.confirmation else _mem._UNSET
        memory_symbols: list[dict] = []
        last_report_id: str | None = None

        # 1. Recent symbols — extracted from user message
        hint = _extract_stock_hint(msg) if context_commit_allowed else None
        if hint and hint.get("symbol"):
            memory_symbols.append(hint)
        entity = skill_data.get("resolved_entity") if isinstance(skill_data, dict) else None
        if context_commit_allowed and isinstance(entity, dict) and entity.get("symbol"):
            memory_symbols.append(entity)
        report_context = skill_data.get("report_context") if isinstance(skill_data, dict) else None
        if context_commit_allowed and isinstance(report_context, dict):
            report_symbol = str(report_context.get("symbol") or "").strip()
            report_market = str(report_context.get("market") or "CN").strip() or "CN"
            if report_symbol:
                memory_symbols.append({
                    "market": report_market,
                    "symbol": report_symbol,
                    "name": report_context.get("stock_name") or report_symbol,
                })
            if report_context.get("report_id"):
                last_report_id = str(report_context.get("report_id"))
        comparison_input = skill_data.get("comparison_input") if isinstance(skill_data, dict) else None
        if context_commit_allowed and isinstance(comparison_input, dict):
            for entity in comparison_input.get("entities") or []:
                symbol = str(entity.get("symbol") or "").strip()
                if not symbol:
                    continue
                memory_symbols.append({
                    "market": str(entity.get("market") or "CN").strip() or "CN",
                    "symbol": symbol,
                    "name": entity.get("name") or entity.get("short_name") or symbol,
                })

        # 3. Intent — from metadata
        intent = (
            meta.get("plan_intent_type")
            or meta.get("skill_name")
            or ("action" if result.confirmation else None)
        )

        # 4. Task state — Planner metadata
        task_state = None
        if meta.get("planner_used"):
            task_state = {
                "planner_used":      True,
                "plan_intent_type":  meta.get("plan_intent_type"),
                "steps":             meta.get("steps", []),
                "skills_used":       meta.get("skills_used", []),
                "tools_used":        meta.get("tools_used", []),
                "failed_steps":      [
                    s for s in meta.get("steps", []) if s.get("status") == "failed"
                ],
            }
        elif meta.get("skill_name"):
            task_state = {
                "planner_used": False,
                "skill_name":   meta.get("skill_name"),
                "tools_used":   meta.get("tools_used", []),
            }

        # 5. Single per-turn context commit.
        if context_commit_allowed or result.confirmation:
            await _mem.apply_memory_updates(
                db,
                session_id,
                user_id,
                symbols=memory_symbols,
                intent=intent if context_commit_allowed else None,
                output_language=output_language if context_commit_allowed else None,
                last_report_id=last_report_id,
                task_state=task_state if context_commit_allowed else None,
                pending_confirmation_id=pending_confirmation,
                strict=strict,
            )

        # C32.1: update extended memory (active_entities, trigger summarization)
        try:
            if strict:
                return  # Summarization is optional and must not roll back publication.
            from app.services.conversation_memory_service import update_memory_after_message  # noqa: PLC0415
            await update_memory_after_message(
                db, session_id, user_id,
                user_msg=msg,
                assistant_answer=result.answer or "",
            )
        except Exception:
            pass  # fire-and-forget

    except Exception:
        log.warning("Orchestrator: C8 memory write failed for session %s (non-fatal)", session_id)
        if strict:
            raise


async def process_confirm(
    confirmation_type: str,
    params: dict,
    db: AsyncSession,
    user_id: uuid.UUID,
    output_language: str = "zh-CN",
) -> ConfirmResult:
    """
    Execute confirmed action with real side effects (C5).
    Routes to the appropriate action tool and converts ActionResult → ConfirmResult.
    """
    try:
        if confirmation_type == "add_watchlist":
            result: ActionResult = await execute_add_to_watchlist(params, db, user_id)
        elif confirmation_type == "create_analysis_run":
            result = await execute_create_analysis_run(params, db, user_id, output_language)
        elif confirmation_type == "create_compare":
            result = execute_create_compare_selection(params)
        else:
            return ConfirmResult(answer="不支持该操作，请重新发起请求。" + _DISCLAIMER, ok=False, error="UNKNOWN_ACTION")
    except Exception:
        log.exception("process_confirm: action %s failed", confirmation_type)
        return ConfirmResult(
            answer="操作执行时发生错误，请稍后重试。" + _DISCLAIMER,
            ok=False, error="ACTION_EXECUTION_FAILED",
        )

    return ConfirmResult(
        answer=result.answer,
        tool_events=result.tool_events,
        cards=result.cards,
        ok=result.ok,
        error=result.error,
    )
