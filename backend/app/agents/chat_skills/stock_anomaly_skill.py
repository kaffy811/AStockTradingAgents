"""
StockAnomalySkill — Phase C6.

Handles questions about why a stock moved recently:
  "中船特气最近为什么涨这么多", "688146 异动分析", "近期表现怎么样" …
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from app.agents.chat_skills.base import (
    BaseSkill,
    SkillContext,
    SkillResult,
    _DISCLAIMER,
)
from app.agents.chat_skills.security_context import resolve_research_security
from app.agents.chat_rag import retrieve_context, RAGReviewCoordinator
from app.agents.grounded_financial_answer import collect_financial_facts
from app.agents.schemas import ToolCallRecord
from app.services.market_data_provenance import format_quote_snapshot
from app.agents.chat_events import safe_emit

_PATTERN = re.compile(
    r"为什么.{0,20}(涨|跌|异动|波动)"
    r"|(涨|跌|异动|波动).{0,20}(原因|为什么|怎么了)"
    r"|异动分析|近期表现|中船特气|688146",
    re.IGNORECASE,
)


class StockAnomalySkill(BaseSkill):
    name = "stock_anomaly_skill"
    description = "分析股票近期异动原因，结合技术面与新闻面"
    intent_examples = [
        "中船特气最近为什么涨这么多",
        "688146 异动分析",
        "这只股票为什么跌",
        "近期表现怎么样",
    ]
    required_tools = ["resolve_stock_tool", "get_quote_tool", "get_kline_summary_tool", "get_latest_news_tool"]
    safety_level = "read_only"
    priority = 40

    def can_handle(self, message: str, context: SkillContext) -> bool:
        return bool(_PATTERN.search(message))

    async def run(self, message: str, context: SkillContext) -> SkillResult:
        events: list = []
        cards: list = []

        await safe_emit(context.event_callback, "skill_started", {
            "skill_name": self.name,
            "skill_spec": self.name,
            "source": "skill_registry",
        })

        # Resolve before retrieval: no data tool may run for an invented subject.
        resolve = await resolve_research_security(message, context)
        events.append(self._result_event(resolve))
        if not resolve.ok or not resolve.data:
            return SkillResult(
                ok=False, skill_name=self.name,
                answer=resolve.summary + _DISCLAIMER,
                tool_events=events, error=resolve.error,
                data={"status": "clarification_required"},
            )
        stock = resolve.data
        security_args = {"market": stock["market"], "symbol": stock["symbol"], "ts_code": stock.get("ts_code")}

        # 0. RAG retrieval + review
        rag_result = await retrieve_context(message, context)
        _coordinator = RAGReviewCoordinator()
        await safe_emit(context.event_callback, "rag_review_started", {"source": "rag_review_coordinator"})
        _coordinator.review(rag_result)
        await safe_emit(context.event_callback, "rag_review_completed", {
            "overall_confidence": rag_result.overall_confidence,
            "documents_count": len(rag_result.documents),
            "approved_for_answer": rag_result.approved,
            "source": "rag_review_coordinator",
        })
        events.append(self._tool_event("rag_retrieve", f"检索到 {len(rag_result.documents)} 份参考资料", "success" if rag_result.ok else "error"))
        events.append(self._tool_event("rag_review", f"可信度：{rag_result.overall_confidence}", "success"))

        # 2. Quote
        quote = await context.tool_registry.call(
            "get_quote_tool", context.db,
            event_callback=context.event_callback,
            name=stock.get("name", stock["symbol"]),
            **security_args,
        )
        events.append(self._result_event(quote))

        # 3. Kline summary
        kline = await context.tool_registry.call(
            "get_kline_summary_tool", context.db,
            event_callback=context.event_callback,
            **security_args,
        )
        events.append(self._result_event(kline))
        facts = collect_financial_facts([
            ToolCallRecord(tool_name=tool, arguments=security_args, raw_result=result.data)
            for tool, result in (("get_quote_tool", quote), ("get_kline_summary_tool", kline))
            if result.ok
        ], cutoff=datetime.now(timezone.utc))
        by_metric = {fact.metric: fact for fact in facts}

        # 4. News
        news = await context.tool_registry.call(
            "get_latest_news_tool", context.db,
            event_callback=context.event_callback,
            market=stock["market"], symbol=stock["symbol"],
            hours_back=72, limit=6,
        )
        events.append(self._result_event(news))

        # ── Build answer ──────────────────────────────────────────────────────
        name_str = stock.get("name", stock["symbol"])
        market_sym = f"{stock['market']}/{stock['symbol']}"

        # Technical summary
        tech_lines: list[str] = []
        price = by_metric.get("price")
        change = by_metric.get("change_pct")
        quote_fact = price or change
        quote_text = ""
        if quote_fact:
            price_text = f"{price.value:f}" if price else "—"
            change_text = f"{change.value:+.2f}%" if change else "—"
            display_quote = {
                "market": stock["market"], "as_of": quote_fact.period,
                "price": price_text, "currency": price.unit if price else None,
                "change_pct": change_text, "stale": quote_fact.quote_status == "stale",
                "cached": quote_fact.quote_status == "cached",
            }
            quote_text = format_quote_snapshot(display_quote)
            change_dir = "unknown"
            if change:
                change_dir = "up" if change.value > 0 else "down" if change.value < 0 else "flat"
            cards.append(self._card("stock_summary", {
                "name": name_str, "market": stock["market"], "symbol": stock["symbol"],
                "price": price_text, "currency": display_quote["currency"], "asOf": quote_fact.period,
                "quoteStatus": quote_fact.quote_status, "changePct": change_text, "changeDir": change_dir,
                "links": [{"label": "查看股票详情", "path": f"/stocks/{market_sym}"}],
            }))
        tech_lines.append(f"- {quote_text}" if quote_text else "- 报价数据或观察时间暂不可用。")

        interval = by_metric.get("period_change_pct")
        if interval and interval.interval_start:
            tech_lines.append(
                f"- 区间 {interval.interval_start[:10]} 至 {interval.period[:10]} "
                f"涨跌幅：**{interval.value:+.2f}%**"
            )
        else:
            tech_lines.append("- K线数据暂不可用，无法获取近期涨跌幅区间")

        # News summary
        news_lines: list[str] = []
        if news.ok and news.data and news.data.get("items"):
            for it in news.data["items"][:3]:
                title = it.get("title", "")
                pub = it.get("publish_time", "")[:10]
                if title:
                    news_lines.append(f"- {title}（{pub}）")
        if not news_lines:
            news_lines.append("- 近72小时内暂无新闻数据")

        answer = (
            f"### 异动研究摘要\n\n"
            f"**{name_str}（{market_sym}）**\n\n"
            f"### 关键发现\n\n"
            f"**技术面：**\n"
            + "\n".join(tech_lines)
            + "\n\n**新闻面：**\n"
            + "\n".join(news_lines)
            + "\n\n**风险点：**\n"
            "- 当前资料不足以判断涨跌原因或后续方向，请结合原始行情与官方披露核实。\n"
            "- 新闻面信息的真实性与持续性有待观察\n\n"
            "### 后续观察\n\n"
            "如需深度分析，可输入「帮我生成综合报告」获取基本面与技术面完整报告。"
            + _DISCLAIMER
            + _coordinator.format_for_answer(rag_result)
        )

        # Card: stock_summary with links
        if not cards:
            cards.append(self._card("stock_summary", {
                "name": name_str,
                "market": stock["market"],
                "symbol": stock["symbol"],
                "summary": "异动研究摘要",
                "links": [
                    {"label": "查看股票详情", "path": f"/stocks/{stock['market']}/{stock['symbol']}"},
                    {
                        "label": "生成综合报告 →",
                        "action": "generate_report",
                        "symbol": stock["symbol"],
                        "market": stock["market"],
                        "name": name_str,
                    },
                ],
            }))

        await safe_emit(context.event_callback, "skill_completed", {
            "skill_name": self.name,
            "ok": True,
            "tools_used": [e.get("name", "") for e in events if e.get("status") == "success"],
            "cards_count": len(cards),
            "source": "skill_registry",
        })

        return SkillResult(
            ok=True,
            skill_name=self.name,
            answer=answer,
            tool_events=events,
            cards=cards,
            data={
                "status": "completed", "resolved_entity": stock,
                "verified_facts": [fact.model_dump(mode="json") for fact in facts],
            },
        )
