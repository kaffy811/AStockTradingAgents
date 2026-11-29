"""
chat_rag/retriever.py — Phase C11 Lightweight RAG Retriever.

Retrieves relevant context from existing internal data sources using
the ToolRegistry (no new dependencies, no external vector DB).

Limits:
  - Max 8 documents total
  - News: max 5 documents
  - Reports: max 3 documents
  - Industry: max 2 documents
  - Failure: returns RAGResult(ok=False), never raises
"""
from __future__ import annotations

import logging
import re
import uuid

from app.agents.chat_rag.base import RAGDocument, RAGResult
from app.agents.chat_skills.base import SkillContext
from app.agents.chat_events import safe_emit
from app.services.security_entity_resolver import security_entity_resolver, ts_code_for

log = logging.getLogger(__name__)

# Max documents per type
_MAX_NEWS = 5
_MAX_REPORTS = 3
_MAX_INDUSTRY = 2
_MAX_TOTAL = 8

# Stock hint extraction (mirrors orchestrator pattern)
_SYMBOL_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)(?:\.(SH|SZ|BJ)\b)?", re.I)
_INDUSTRY_WORDS = re.compile(r"行业|板块|热点|半导体|电子|新能源|医药|消费")


def _extract_hint(query: str) -> dict | None:
    """Extract explicit market/symbol/name from query string without DB access."""
    # Explicit symbol
    m = _SYMBOL_RE.search(query)
    if m:
        sym = m.group(1)
        suffix = (m.group(2) or "").upper()
        market = "CN"
        code = f"{sym}.{suffix}" if suffix else ts_code_for(market, sym)
        return {"market": market, "symbol": sym, "ts_code": code, "name": sym, "query": sym}
    return None


async def _extract_hint_async(query: str, context: SkillContext) -> dict | None:
    """Extract a security hint using explicit codes first, then the shared resolver."""
    hint = _extract_hint(query)
    if hint is not None:
        return hint
    db = getattr(context, "db", None)
    if db is None or not hasattr(db, "execute"):
        return None
    try:
        entity = await security_entity_resolver.resolve_one(db, query, min_confidence=0.78)
    except Exception:
        return None
    if entity is not None:
        return entity.to_hint()
    return None


async def retrieve_context(query: str, context: SkillContext) -> RAGResult:
    """
    Retrieve relevant context documents using existing ToolRegistry tools.

    Returns RAGResult with up to 8 RAGDocuments from:
    - News (external_content=True)
    - Reports (internal_content=True)
    - Industry data (internal_content=True)
    """
    docs: list[RAGDocument] = []

    from app.agents.chat_request_router import plan_request, RequestRoute
    if plan_request(query).route in {RequestRoute.POLICY, RequestRoute.ACCOUNT, RequestRoute.EXECUTION, RequestRoute.ADVICE}:
        return RAGResult(ok=False, query=query, documents=[], error='RAG_NAMESPACE_MISMATCH')

    try:
        hint = await _extract_hint_async(query, context)
        is_industry_query = bool(_INDUSTRY_WORDS.search(query))
        is_report_query = bool(re.search(r"历史报告|最近报告|上次报告|报告解释|解释报告", query))
        is_watchlist_query = bool(re.search(r"自选股|自选", query))

        await safe_emit(context.event_callback, "rag_retrieve_started", {
            "query": query[:100],
            "max_docs": _MAX_TOTAL,
            "source": "rag_retriever",
        })

        # ── 1. News retrieval ─────────────────────────────────────────────────
        if hint and not is_report_query:
            code = hint.get("ts_code") or ts_code_for(hint["market"], hint["symbol"])
            news_result = await context.tool_registry.call(
                "get_latest_news_tool", context.db,
                event_callback=context.event_callback,
                market=hint["market"], symbol=hint["symbol"],
                ts_code=code,
                hours_back=168, limit=_MAX_NEWS,
            )
            if news_result.ok and news_result.data and news_result.data.get("items"):
                for i, item in enumerate(news_result.data["items"][:_MAX_NEWS]):
                    if (item.get("market") != hint["market"] or item.get("ts_code") != code
                            or item.get("source_type") != "official_disclosure" or not item.get("evidence_id")):
                        continue
                    docs.append(RAGDocument(
                        doc_id=f"news_{i}",
                        source_type="news",
                        title=item.get("title", ""),
                        summary=item.get("summary", item.get("title", ""))[:200],
                        source=item.get("source", "内部新闻数据"),
                        published_at=item.get("publish_time", ""),
                        market=item["market"],
                        symbol=item["ts_code"].partition(".")[0],
                        external_content=True,
                        internal_content=False,
                        confidence=0.7,
                    ))

        # ── 2. Reports retrieval ──────────────────────────────────────────────
        if (hint or is_report_query) and len(docs) < _MAX_TOTAL:
            report_result = await context.tool_registry.call(
                "get_recent_reports_tool", context.db,
                event_callback=context.event_callback,
                user_id=context.user_id, limit=_MAX_REPORTS,
            )
            if report_result.ok and report_result.data and report_result.data.get("items"):
                items = report_result.data["items"]
                if hint:
                    items = [
                        it for it in items
                        if it.get("symbol") == hint.get("symbol") and it.get("market") == hint.get("market")
                    ]
                for i, item in enumerate(items[:_MAX_REPORTS]):
                    if len(docs) >= _MAX_TOTAL:
                        break
                    docs.append(RAGDocument(
                        doc_id=f"report_{i}",
                        source_type="report",
                        title=item.get("title", f"研究报告 #{item.get('id', i)}"),
                        summary=item.get("summary", "")[:200] or "历史研究报告",
                        source="TradingAgents 内部报告",
                        published_at=item.get("created_at", ""),
                        market=item.get("market"),
                        symbol=item.get("symbol"),
                        external_content=False,
                        internal_content=True,
                        confidence=0.9,
                        metadata={"report_id": item.get("id"), "scope": item.get("scope")},
                    ))

        # ── 3. Industry data ──────────────────────────────────────────────────
        if is_industry_query and len(docs) < _MAX_TOTAL:
            industry_result = await context.tool_registry.call(
                "get_industry_hot_tool", context.db,
                event_callback=context.event_callback,
            )
            if industry_result.ok and industry_result.data:
                items = industry_result.data.get("industries", [])[:_MAX_INDUSTRY]
                for i, item in enumerate(items):
                    if len(docs) >= _MAX_TOTAL:
                        break
                    docs.append(RAGDocument(
                        doc_id=f"industry_{i}",
                        source_type="industry",
                        title=f"{item.get('name', '行业')} 热度数据",
                        summary=f"热度评分：{item.get('hot_score', 0):.1f}，近期涨跌幅：{item.get('avg_change_pct', 0):.1f}%",
                        source="申万行业数据",
                        external_content=False,
                        internal_content=True,
                        confidence=0.85,
                    ))

        source_types = list({d.source_type for d in docs[:_MAX_TOTAL]})
        await safe_emit(context.event_callback, "rag_retrieve_completed", {
            "ok": True,
            "documents_count": len(docs[:_MAX_TOTAL]),
            "source_types": source_types,
            "source": "rag_retriever",
        })
        return RAGResult(
            ok=True,
            query=query,
            documents=docs[:_MAX_TOTAL],
        )

    except Exception as exc:
        log.warning("RAG retriever failed for query %r: %s", query, exc)
        await safe_emit(context.event_callback, "rag_retrieve_completed", {
            "ok": False,
            "error": "retriever_failed",
            "source": "rag_retriever",
        })
        return RAGResult(
            ok=False,
            query=query,
            documents=[],
            error=str(exc),
        )
