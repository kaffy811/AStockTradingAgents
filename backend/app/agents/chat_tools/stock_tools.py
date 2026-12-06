"""
Stock-related read-only tools (Phase C4):
  - resolve_stock_tool     — name/code → {market, symbol, name}
  - get_quote_tool         — real-time quote
  - get_kline_summary_tool — 20-day kline stats
  - get_latest_news_tool   — recent news items

All tools return ToolResult.  None raise exceptions to callers.
Financial safety: no 买入/卖出/持有/目标价 in outputs.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.chat_tools.base import BaseTool
from app.agents.chat_tools.tool_result import ToolResult
from app.services.kline_interval import make_close_interval
from app.services.market_data_provenance import (
    MarketDataProvenanceError, format_quote_snapshot, quote_freshness, source_identifier,
    validate_chat_quote, validate_market_data,
)
from app.services.chat_company_news import company_news_publication
from app.services.security_entity_resolver import security_entity_resolver, ts_code_for
from app.services.stock_data_service import stock_data_service

log = logging.getLogger(__name__)

# ── helpers ───────────────────────────────────────────────────────────────────

def _card(card_type: str, data: dict) -> dict:
    return {"type": card_type, "data": data}


def _supported_market_data_code(market: str, symbol: str, ts_code: str) -> bool:
    # The Chat quote/K-line adapters address Shanghai and Shenzhen A-shares.
    # Tushare EOD and reports have a separate exchange-qualified transport.
    if ts_code != ts_code_for(market, symbol):
        return False
    return market != "CN" or (
        (ts_code.endswith(".SH") and symbol.startswith("6"))
        or (ts_code.endswith(".SZ") and symbol.startswith(("0", "3")))
    )


def _market_data_failure(tool_name: str, error: str) -> ToolResult:
    return ToolResult(ok=False, tool_name=tool_name, summary="行情数据暂不可用", error=error)


# ── resolve_stock_tool ────────────────────────────────────────────────────────

class ResolveStockTool(BaseTool):
    @property
    def name(self) -> str:
        return "resolve_stock_tool"

    async def run(self, db: AsyncSession, **kwargs: Any) -> ToolResult:
        query: str = kwargs.get("query", "").strip()
        market: str = kwargs.get("market", "CN").upper()

        if not query:
            return ToolResult(ok=False, tool_name=self.name, summary="缺少查询词", error="query is empty")

        try:
            resolved = await security_entity_resolver.resolve(db, query, market_hint=market, min_confidence=0.72)
        except Exception as exc:
            log.warning("resolve_stock_tool: resolver failed [%s/%s]: %s", market, query, exc)
            return ToolResult(ok=False, tool_name=self.name, summary="股票解析失败", error=str(exc))

        if resolved.get("ambiguity"):
            return ToolResult(
                ok=False,
                tool_name=self.name,
                summary="证券名称存在歧义，请选择具体标的",
                error="ambiguous_security",
                data={"candidates": resolved.get("candidates", [])},
                source="security_entity_resolver",
            )

        entities = resolved.get("entities") or []
        if not entities:
            return ToolResult(ok=False, tool_name=self.name, summary=f"未找到股票：{query}", error="no results")

        top = entities[0]
        data = top.to_dict() if hasattr(top, "to_dict") else dict(top)
        return ToolResult(
            ok=True,
            tool_name=self.name,
            summary=f"{data.get('market', market)}/{data['symbol']} → {data.get('short_name') or data.get('full_name') or data['symbol']}",
            data={
                "market":  data.get("market", market),
                "symbol":  data["symbol"],
                "name":    data.get("short_name") or data.get("full_name") or data["symbol"],
                "industry_name": data.get("industry"),
                "entity": data,
            },
            source="security_entity_resolver",
        )


# ── get_quote_tool ────────────────────────────────────────────────────────────

class GetQuoteTool(BaseTool):
    from app.agents.chat_tools.arguments import QuoteArguments
    arguments_model = QuoteArguments
    timeout_seconds = 8.0

    @property
    def name(self) -> str:
        return "get_quote_tool"

    async def run(self, db: AsyncSession, **kwargs: Any) -> ToolResult:
        market: str = kwargs.get("market", "CN").upper()
        symbol: str = kwargs.get("symbol", "").strip()
        name: str   = kwargs.get("name", symbol)

        if not symbol:
            return ToolResult(ok=False, tool_name=self.name, summary="缺少股票代码", error="symbol is empty")

        ts_code = kwargs.get("ts_code") or ts_code_for(market, symbol)
        if not _supported_market_data_code(market, symbol, ts_code):
            return _market_data_failure(self.name, "MARKET_DATA_EXCHANGE_UNSUPPORTED")
        cutoff = datetime.now(timezone.utc)
        quote = await asyncio.to_thread(
            stock_data_service.get_quote_optional, market, symbol, observation_cutoff=cutoff,
        )
        if quote is None:
            return ToolResult(
                ok=False, tool_name=self.name,
                summary=f"行情数据暂不可用（{market}/{symbol}）",
                error="quote unavailable",
            )

        try:
            checked = validate_chat_quote(market, symbol, quote, ts_code=ts_code, cutoff=cutoff)
        except MarketDataProvenanceError as exc:
            return _market_data_failure(self.name, str(exc))

        price = f"{checked.price:f}" if checked.price is not None else "—"
        change_str, change_dir = "—", "unknown"
        if checked.change_pct is not None:
            change_str = f"{checked.change_pct:+.2f}%"
            change_dir = "up" if checked.change_pct > 0 else "down" if checked.change_pct < 0 else "flat"
        provider = source_identifier(quote.get("provider") or quote.get("source"))
        data = {
            "market": market, "symbol": symbol, "name": name,
            "price": price, "change_pct": change_str, "change_dir": change_dir,
            "ts_code": ts_code, "currency": checked.currency, "provider": provider,
            "source_symbol": quote.get("source_symbol") or quote.get("symbol") or quote.get("ts_code"),
            "as_of": checked.observed_at.isoformat(),
            "available_at": checked.available_at.isoformat() if checked.available_at else None,
            "cached": quote.get("cached") is True, "stale": quote.get("stale") is True,
            "raw": quote,
        }
        from app.services.chat_market_evidence import admit_quote, canonical_quote
        try:
            evidence = admit_quote(data, ts_code, cutoff)
            data = canonical_quote(data, evidence)
            data['evidence_bundle'] = evidence.model_dump(mode='json')
            price, change_str, change_dir = data['price'], data['change_pct'], data['change_dir']
        except ValueError:
            return _market_data_failure(self.name, 'MARKET_EVIDENCE_SOURCE_OR_VALUES_UNAVAILABLE')
        card = _card("stock_summary", {
            "name": name, "market": market, "symbol": symbol,
            "price": price, "currency": checked.currency, "asOf": data["as_of"],
            "quoteStatus": quote_freshness(data), "changePct": change_str, "changeDir": change_dir,
            "links": [{"label": "查看股票详情", "path": f"/stocks/{market}/{symbol}"}],
        })
        return ToolResult(
            ok=True, tool_name=self.name, summary=format_quote_snapshot(data),
            data=data, cards=[card], source=provider or "stock_data_service",
        )


# ── get_kline_summary_tool ────────────────────────────────────────────────────

class GetKlineSummaryTool(BaseTool):
    @property
    def name(self) -> str:
        return "get_kline_summary_tool"

    async def run(self, db: AsyncSession, **kwargs: Any) -> ToolResult:
        market: str = kwargs.get("market", "CN").upper()
        symbol: str = kwargs.get("symbol", "").strip()
        limit: int  = int(kwargs.get("limit", 20))

        if not symbol:
            return ToolResult(ok=False, tool_name=self.name, summary="缺少股票代码", error="symbol is empty")

        ts_code = kwargs.get("ts_code") or ts_code_for(market, symbol)
        if not _supported_market_data_code(market, symbol, ts_code):
            return _market_data_failure(self.name, "MARKET_DATA_EXCHANGE_UNSUPPORTED")
        cutoff = datetime.now(timezone.utc)
        try:
            bars = await asyncio.to_thread(stock_data_service.get_kline_for_agent, market, symbol, limit=limit)
        except Exception as exc:
            log.warning("get_kline_summary_tool: failed [%s/%s]: %s", market, symbol, exc)
            return ToolResult(ok=False, tool_name=self.name, summary="K线数据暂不可用", error=str(exc))

        if not bars:
            return ToolResult(ok=False, tool_name=self.name, summary="K线数据为空", error="empty bars")

        try:
            provenance = [
                validate_market_data(market, symbol, bar, ts_code=ts_code, cutoff=cutoff, series=True)
                for bar in bars
            ]
        except MarketDataProvenanceError as exc:
            return _market_data_failure(self.name, str(exc))
        dates = [observed for _, observed, _ in provenance]
        available = max((stamp for _, _, stamp in provenance if stamp is not None), default=None)
        known_dates = [stamp for stamp in dates if stamp is not None]
        if len(bars) > 1 and len(known_dates) != len(bars):
            return _market_data_failure(self.name, "MARKET_DATA_TIME_UNAVAILABLE")
        if known_dates != sorted(set(known_dates)):
            return _market_data_failure(self.name, "MARKET_DATA_SERIES_ORDER_INVALID")
        provider = source_identifier(bars[-1].get("provider"))

        interval = None
        if len(bars) >= 2:
            first, last = bars[0], bars[-1]
            interval = make_close_interval(
                dates[0], first.get("close", first.get("c")),
                dates[-1], last.get("close", last.get("c")),
            )
            if interval is None:
                return _market_data_failure(self.name, "MARKET_DATA_ENDPOINT_UNAVAILABLE")
        summary_txt = f"获取 {len(bars)} 根 K 线"
        if interval is not None:
            summary_txt += f"，区间涨跌幅 {interval.change_pct:+.2f}%"

        result = ToolResult(
            ok=True,
            tool_name=self.name,
            summary=summary_txt,
            data={
                "market": market, "symbol": symbol,
                "bars_count": len(bars),
                "period_change_pct": float(interval.change_pct) if interval else None,
                "close_interval": interval.metadata() if interval else None,
                "ts_code": ts_code, "provider": provider,
                "as_of": dates[-1].isoformat() if dates[-1] else None,
                "available_at": available.isoformat() if available else None,
                "adjustment_requested": bars[-1].get("adjustment_requested"),
                "bars_sample": bars[-5:],   # last 5 bars for orchestrator
            },
            source=provider or "stock_data_service",
        )
        if interval is not None:
            from app.services.chat_market_evidence import admit_interval
            try:
                result.data['evidence_bundle'] = admit_interval(result.data, ts_code, cutoff).model_dump(mode='json')
            except ValueError:
                return _market_data_failure(self.name, 'MARKET_INTERVAL_EVIDENCE_UNAVAILABLE')
        return result


# ── get_latest_news_tool ──────────────────────────────────────────────────────

class GetLatestNewsTool(BaseTool):
    @property
    def name(self) -> str:
        return "get_latest_news_tool"

    async def run(self, db: AsyncSession, **kwargs: Any) -> ToolResult:
        market = str(kwargs.get("market", "CN")).upper()
        symbol = str(kwargs.get("symbol", "")).strip()
        hours_back = max(1, min(720, int(kwargs.get("hours_back", 72))))
        limit = max(1, min(8, int(kwargs.get("limit", 6))))
        ts_code = kwargs.get("ts_code") or ts_code_for(market, symbol)
        if market != "CN" or not re.fullmatch(r"[0-9]{6}", symbol) or not isinstance(ts_code, str) or (
            not re.fullmatch(rf"{symbol}\.(SH|SZ|BJ)", ts_code)
        ):
            return ToolResult(ok=False, tool_name=self.name, summary="缺少可核对的 A 股证券代码",
                              error="COMPANY_NEWS_SUBJECT_UNRESOLVED")

        from app.services.company_news_digest import company_news_digest, NewsWindow
        cutoff = datetime.now(timezone.utc)
        digest = await company_news_digest(
            db, ts_code=ts_code, company_name=str(kwargs.get('company_name') or symbol),
            window=NewsWindow(cutoff - timedelta(hours=hours_back), cutoff, cutoff, hours_back),
            include_media=kwargs.get('official_only') is not True, official_lookup=company_news_publication,
        )
        records, fulfillment, reason = digest['records'], digest['fulfillment'], digest['reason_code']
        items = [
            {**record, "publish_time": record["published_at"], "url": record["source_url"], "summary": record["title"]}
            for record in records[:limit]
        ]
        return ToolResult(
            ok=reason != "COMPANY_NEWS_QUERY_FAILED", tool_name=self.name,
            summary=f"读取 {len(items)} 条消息，媒体报道与官方公告已分别标注，覆盖可能不完整",
            error=reason if reason == "COMPANY_NEWS_QUERY_FAILED" else None, source="company_news_labelled",
            data={"market": market, "symbol": symbol, "items": items, "count": len(items), "fulfillment": fulfillment,
                  "as_of": digest['as_of'], "coverage": digest['coverage'], "limitations": digest['limitations'],
                  "reason_code": reason, "source_status": {"official": digest['official_status'], "media": digest['media_status']}},
        )
