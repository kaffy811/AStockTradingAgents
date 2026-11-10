"""
StockDataService — 股票数据统一入口，带多数据源 fallback 和内存缓存。

Provider 顺序
─────────────
CN A股 quote：
  1. EastmoneyDirectProvider  (直连 push2.eastmoney.com, trust_env=False)
  2. SinaQuoteProvider        (hq.sinajs.cn, gb18030)
  3. TencentQuoteProvider(CN) (qt.gtimg.cn, gb18030)
  4. stale cache → HTTP 200 + stale=true
  5. 无缓存 → HTTP 503

HK 港股 quote：
  1. TencentQuoteProvider(HK) (qt.gtimg.cn/q=hk00700)
  2. AkShare 实时 quote
  3. stale cache → HTTP 200 + stale=true
  4. 无缓存 → HTTP 503
  （本轮已移除 yfinance，避免 Yahoo 429 拖慢接口）

CN A股 kline：
  1. EastmoneyKlineProvider (push2his.eastmoney.com, trust_env=False)
  2. TencentKlineProvider   (web.ifzq.gtimg.cn, 直连，已验证可用)
  3. AkShare kline
  4. stale cache → HTTP 200 + stale=true
  5. 无缓存 → HTTP 503
  （本轮已移除 yfinance）

HK 港股 kline：
  1. TencentKlineProvider   (web.ifzq.gtimg.cn/q=hk00700，直连，已验证可用)
  2. AkShare kline
  3. stale cache → HTTP 200 + stale=true
  4. 无缓存 → HTTP 503
  （本轮已移除 yfinance）

规则：
  - 有 stale cache 时一律返回 HTTP 200，不返回 502 / 503。
  - 完全无缓存时才返回 HTTP 503，不再返回 HTTP 502。
  - Agent / Router 只调用本 Service，不直接 import Provider。
  - get_quote() 返回 QuoteResult；get_kline() 返回 KlineResult。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial

from app.data.providers.akshare_provider import AkShareStockDataProvider
from app.data.providers.baostock_provider import BaoStockDataProvider
from app.data.providers.eastmoney_provider import EastmoneyDirectProvider, EastmoneyKlineProvider
from app.data.providers.sina_provider import SinaQuoteProvider
from app.data.providers.tencent_provider import TencentQuoteProvider, TencentKlineProvider
from app.data.providers.yfinance_provider import YFinanceStockDataProvider
from app.data.providers.base import BaseStockDataProvider
from app.services import stock_cache_service as cache
from app.services.market_data_provenance import (
    MarketDataProvenanceError, source_identifier, validate_chat_quote, validate_display_quote, validate_market_data,
)

log = logging.getLogger(__name__)

_SUPPORTED_MARKETS = {"CN", "HK"}


# ── 返回结构 ──────────────────────────────────────────────────────────────────

@dataclass
class QuoteResult:
    """
    get_quote() 统一返回结构。
    Router 读取 http_status 决定响应码，业务逻辑不扩散到 Router。
    """
    data: dict
    provider: str
    cached: bool = False
    stale: bool = False
    fallback_chain: list[dict] = field(default_factory=list)
    message: str | None = None
    http_status: int = 200


@dataclass
class KlineResult:
    """
    get_kline() 统一返回结构（与 QuoteResult 对称）。
    stale=true 表示返回的是历史缓存；http_status=503 表示完全无数据。
    """
    bars: list[dict]
    provider: str
    cached: bool = False
    stale: bool = False
    fallback_chain: list[dict] = field(default_factory=list)
    message: str | None = None
    http_status: int = 200


# ── 参数校验 ──────────────────────────────────────────────────────────────────

def _validate(market: str, symbol: str) -> str:
    m = market.upper()
    if m not in _SUPPORTED_MARKETS:
        raise ValueError(f"Unsupported market '{market}'. Use CN or HK.")
    if not symbol:
        raise ValueError("symbol 不能为空。")
    return m


# ── kline 最后一条 → quote 构造 ───────────────────────────────────────────────

def _quote_from_kline(symbol: str, bar: dict) -> dict:
    """用最后一条 K 线构造简化 quote，保证 quote 不因实时接口失败而中断分析。"""
    return {
        "symbol":      symbol,
        "name":        None,
        "price":       bar.get("close"),   # 与实时 quote 字段名一致
        "open":        bar.get("open"),
        "high":        bar.get("high"),
        "low":         bar.get("low"),
        "prev_close":  None,
        "volume":      bar.get("volume"),
        "amount":      bar.get("amount"),
        "change":      None,
        "change_pct":  None,
        "trade_date":  bar.get("date"),
        "source_note": "quote_from_kline",
    }


# ── StockDataService ──────────────────────────────────────────────────────────

class StockDataService:

    def __init__(self) -> None:
        # CN A股 quote 专用（直连，不走 akshare）
        self._eastmoney       = EastmoneyDirectProvider()
        self._sina            = SinaQuoteProvider()
        self._tencent_quote   = TencentQuoteProvider()    # CN + HK quote

        # Kline providers
        self._eastmoney_kline = EastmoneyKlineProvider()  # CN kline (trust_env=False)
        self._tencent_kline   = TencentKlineProvider()    # CN + HK kline (直连)

        # 通用 providers（作为备用）
        self._akshare:  BaseStockDataProvider = AkShareStockDataProvider()
        self._yfinance: BaseStockDataProvider = YFinanceStockDataProvider()
        self._baostock: BaseStockDataProvider = BaoStockDataProvider()   # stub

    # =========================================================================
    # Quote
    # =========================================================================

    def get_quote(
        self, market: str, symbol: str, *, observation_cutoff: datetime | None = None,
    ) -> QuoteResult:
        """
        获取最新 quote，返回 QuoteResult（含 http_status）。

        CN fallback: Eastmoney → Sina → Tencent(CN) → stale → 503
        HK fallback: Tencent(HK) → AkShare → stale → 503

        With an observation cutoff, every candidate must qualify for Chat.

        Raises:
            ValueError – 参数非法（→ HTTP 400）
        """
        market = _validate(market, symbol)

        # 主缓存命中（TTL 内）
        accept = partial(self._accept_quote, market, symbol, observation_cutoff=observation_cutoff)
        cached_payload, hit = cache.get_quote_cache(market, symbol, accept=accept)
        if hit:
            log.debug("Cache HIT quote [%s/%s]", market, symbol)
            return QuoteResult(
                data=cached_payload["data"],
                provider=cached_payload["provider"],
                cached=True,
                fallback_chain=cached_payload.get("fallback_chain", []),
            )

        return self._get_provider_quote(market, symbol, observation_cutoff)

    @staticmethod
    def _accept_quote(
        market: str, symbol: str, payload: object, observation_cutoff: datetime | None,
    ) -> bool:
        if not isinstance(payload, dict):
            return False
        data = payload.get("data")
        provider = source_identifier(payload.get("provider"))
        if not isinstance(data, dict) or provider in (None, "kline_proxy"):
            return False
        try:
            checked = {**data, "provider": provider}
            if observation_cutoff is None:
                validate_display_quote(market, symbol, checked, cutoff=datetime.now(timezone.utc))
            else:
                validate_chat_quote(market, symbol, checked, cutoff=observation_cutoff)
        except MarketDataProvenanceError as exc:
            log.info("quote_candidate_rejected [%s/%s] provider=%s reason=%s", market, symbol, provider, exc)
            return False
        return True

    def _get_provider_quote(
        self, market: str, symbol: str, observation_cutoff: datetime | None,
    ) -> QuoteResult:
        errors: list[str] = []
        fallback_chain: list[dict] = []
        providers = (
            [(self._eastmoney, "eastmoney"), (self._sina, "sina"), (self._tencent_quote, "tencent")]
            if market == "CN"
            else [(self._tencent_quote, "tencent_hk"), (self._akshare, "akshare")]
        )

        for provider, name in providers:
            try:
                data = provider.get_quote(market, symbol)
                if not self._accept_quote(market, symbol, {"data": data, "provider": name}, observation_cutoff):
                    reason = "CHAT_QUOTE_PROVENANCE_UNAVAILABLE" if observation_cutoff else "QUOTE_PROVENANCE_UNAVAILABLE"
                    fallback_chain.append({"source": name, "error": reason})
                    continue
                fallback_chain.append({"source": name, "status": "ok"})
                data = {**data, "fetched_at": datetime.now(timezone.utc).isoformat()}
                cache.set_quote_cache(market, symbol, data, name, fallback_chain)
                return QuoteResult(data=data, provider=name, fallback_chain=fallback_chain)
            except Exception as exc:
                msg = str(exc)
                log.warning("%s quote failed [%s/%s]: %s", name, market, symbol, msg)
                errors.append(f"{name}: {msg}")
                fallback_chain.append({"source": name, "error": msg})

        return self._stale_or_503_quote(market, symbol, errors, fallback_chain, observation_cutoff)

    # ── quote stale 兜底 ──────────────────────────────────────────────────────

    def _stale_or_503_quote(
        self,
        market: str,
        symbol: str,
        errors: list[str],
        fallback_chain: list[dict],
        observation_cutoff: datetime | None = None,
    ) -> QuoteResult:
        stale_payload, found = cache.get_quote_stale(market, symbol)
        if found and self._accept_quote(market, symbol, stale_payload, observation_cutoff):
            log.warning("所有实时 quote 源失败 [%s/%s]，返回 stale 缓存。", market, symbol)
            return QuoteResult(
                data=stale_payload["data"],
                provider=stale_payload.get("provider", "cache"),
                cached=True,
                stale=True,
                fallback_chain=fallback_chain + [{"source": "stale_cache", "status": "ok"}],
                message="实时行情源暂时不可用，当前展示最近一次缓存数据",
                http_status=200,
            )

        # Last resort: derive quote from the most recent kline bar in cache
        kline_proxy = self._kline_proxy_quote(market, symbol) if observation_cutoff is None else None
        if kline_proxy is not None:
            log.warning(
                "所有实时 quote 源均失败且无 stale 缓存 [%s/%s]，使用 K 线最近收盘价代理。",
                market, symbol,
            )
            return QuoteResult(
                data={
                    **kline_proxy,
                    "is_realtime":  False,
                    "reason_code":  "REALTIME_QUOTE_UNAVAILABLE",
                },
                provider="kline_proxy",
                cached=True,
                stale=True,
                fallback_chain=fallback_chain + [{"source": "kline_proxy", "status": "ok"}],
                message="非实时行情，来自最近K线收盘价（实时源暂不可用）",
                http_status=200,
            )

        detail = "\n".join(f"  - {e}" for e in errors)
        log.error("所有 quote 源均失败且无任何缓存 [%s/%s]", market, symbol)
        return QuoteResult(
            data={
                "reason_code": "PROVIDER_REMOTE_CLOSED" if any("Remote end closed" in e for e in errors)
                               else "NETWORK_UNAVAILABLE",
            },
            provider="none",
            fallback_chain=fallback_chain + [{"source": "stale_cache", "status": "no data"}],
            message=f"所有实时行情源均不可用，且无历史缓存数据。\n{detail}",
            http_status=503,
        )

    # ── kline proxy: last-resort quote from most recent bar ──────────────────

    def _kline_proxy_quote(self, market: str, symbol: str) -> dict | None:
        """
        Try to build a minimal quote dict from the most recent kline bar in cache.
        Returns a dict with close/volume/date fields, or None if no kline cache exists.
        """
        # Try common kline cache keys (daily, qfq, various limits)
        for period in ("daily",):
            for adjust in ("", "none"):
                for limit in (120, 90, 30, 10):
                    payload, found = cache.get_kline_stale(market, symbol, period, adjust, limit)
                    if found and payload:
                        bars = payload.get("bars") or []
                        if bars:
                            bar = bars[-1]   # most recent bar
                            try:
                                validate_market_data(market, symbol, {**bar, "provider": payload.get("provider")},
                                                     series=True, require_observed=True, display_dates=True)
                            except MarketDataProvenanceError:
                                continue
                            quote = {
                                "price":      bar.get("close"),
                                "current":    bar.get("close"),
                                "close":      bar.get("close"),
                                "open":       bar.get("open"),
                                "high":       bar.get("high"),
                                "low":        bar.get("low"),
                                "volume":     (bar.get("volume") * 100 if market.upper() == "CN"
                                               and bar.get("volume") is not None else bar.get("volume")),
                                "trade_date": bar.get("date") or bar.get("trade_date"),
                                "source":     "kline_proxy",
                                "symbol":     symbol,
                                "currency":   "CNY" if market == "CN" else "HKD",
                            }
                            try:
                                validate_display_quote(market, symbol, quote, cutoff=datetime.now(timezone.utc))
                            except MarketDataProvenanceError:
                                continue
                            return quote
        return None

    # =========================================================================
    # Kline
    # =========================================================================

    def get_kline(
        self,
        market: str,
        symbol: str,
        period: str = "daily",
        adjust: str = "",
        limit: int = 120,
    ) -> KlineResult:
        """
        获取 OHLCV K线数据，返回 KlineResult（含 http_status）。

        CN fallback: EastmoneyKline → AkShare → stale → 503
        HK fallback: AkShare → stale → 503

        Raises:
            ValueError – 参数非法（→ HTTP 400）
        """
        market = _validate(market, symbol)

        # 主缓存命中（TTL 内）
        cached_payload, hit = cache.get_kline_cache(market, symbol, period, adjust, limit)
        if hit:
            log.debug("Cache HIT kline [%s/%s %s %s limit=%d]", market, symbol, period, adjust, limit)
            return KlineResult(
                bars=cached_payload["bars"],
                provider=cached_payload["provider"],
                cached=True,
                fallback_chain=cached_payload.get("fallback_chain", []),
            )

        if market == "CN":
            return self._get_kline_cn(symbol, period, adjust, limit)
        return self._get_kline_hk(symbol, period, adjust, limit)

    # ── CN kline chain ────────────────────────────────────────────────────────

    def _get_kline_cn(
        self, symbol: str, period: str, adjust: str, limit: int
    ) -> KlineResult:
        """CN A股 kline: EastmoneyKline → TencentKline → AkShare → stale → 503"""
        errors: list[str] = []
        fallback_chain: list[dict] = []

        # 1. EastmoneyKline（主，直连，trust_env=False）
        try:
            bars = self._eastmoney_kline.get_kline("CN", symbol, period, adjust, limit)
            fallback_chain.append({"source": "eastmoney_kline", "status": "ok"})
            cache.set_kline_cache("CN", symbol, period, adjust, limit, bars, "eastmoney_kline", fallback_chain)
            return KlineResult(bars=bars, provider="eastmoney_kline", fallback_chain=fallback_chain)
        except Exception as exc:
            msg = str(exc)
            log.warning("EastmoneyKline failed [CN/%s]: %s", symbol, msg)
            errors.append(f"eastmoney_kline: {msg}")
            fallback_chain.append({"source": "eastmoney_kline", "error": msg})

        # 2. TencentKline（直连，已验证可用）
        try:
            bars = self._tencent_kline.get_kline("CN", symbol, period, adjust, limit)
            fallback_chain.append({"source": "tencent_kline", "status": "ok"})
            cache.set_kline_cache("CN", symbol, period, adjust, limit, bars, "tencent_kline", fallback_chain)
            return KlineResult(bars=bars, provider="tencent_kline", fallback_chain=fallback_chain)
        except Exception as exc:
            msg = str(exc)
            log.warning("TencentKline failed [CN/%s]: %s", symbol, msg)
            errors.append(f"tencent_kline: {msg}")
            fallback_chain.append({"source": "tencent_kline", "error": msg})

        # 3. AkShare（备用）
        try:
            bars = self._akshare.get_kline("CN", symbol, period, adjust, limit)
            fallback_chain.append({"source": "akshare", "status": "ok"})
            cache.set_kline_cache("CN", symbol, period, adjust, limit, bars, "akshare", fallback_chain)
            return KlineResult(bars=bars, provider="akshare", fallback_chain=fallback_chain)
        except Exception as exc:
            msg = str(exc)
            log.warning("AkShare kline failed [CN/%s]: %s", symbol, msg)
            errors.append(f"akshare: {msg}")
            fallback_chain.append({"source": "akshare", "error": msg})

        return self._stale_or_503_kline("CN", symbol, period, adjust, limit, errors, fallback_chain)

    # ── HK kline chain ────────────────────────────────────────────────────────

    def _get_kline_hk(
        self, symbol: str, period: str, adjust: str, limit: int
    ) -> KlineResult:
        """HK 港股 kline: TencentKline → AkShare → stale → 503"""
        errors: list[str] = []
        fallback_chain: list[dict] = []

        # 1. TencentKline HK（直连，已验证可用）
        try:
            bars = self._tencent_kline.get_kline("HK", symbol, period, adjust, limit)
            fallback_chain.append({"source": "tencent_kline", "status": "ok"})
            cache.set_kline_cache("HK", symbol, period, adjust, limit, bars, "tencent_kline", fallback_chain)
            return KlineResult(bars=bars, provider="tencent_kline", fallback_chain=fallback_chain)
        except Exception as exc:
            msg = str(exc)
            log.warning("TencentKline failed [HK/%s]: %s", symbol, msg)
            errors.append(f"tencent_kline: {msg}")
            fallback_chain.append({"source": "tencent_kline", "error": msg})

        # 2. AkShare（备用）
        try:
            bars = self._akshare.get_kline("HK", symbol, period, adjust, limit)
            fallback_chain.append({"source": "akshare", "status": "ok"})
            cache.set_kline_cache("HK", symbol, period, adjust, limit, bars, "akshare", fallback_chain)
            return KlineResult(bars=bars, provider="akshare", fallback_chain=fallback_chain)
        except Exception as exc:
            msg = str(exc)
            log.warning("AkShare kline failed [HK/%s]: %s", symbol, msg)
            errors.append(f"akshare: {msg}")
            fallback_chain.append({"source": "akshare", "error": msg})

        return self._stale_or_503_kline("HK", symbol, period, adjust, limit, errors, fallback_chain)

    # ── kline stale 兜底 ──────────────────────────────────────────────────────

    def _stale_or_503_kline(
        self,
        market: str,
        symbol: str,
        period: str,
        adjust: str,
        limit: int,
        errors: list[str],
        fallback_chain: list[dict],
    ) -> KlineResult:
        stale_payload, found = cache.get_kline_stale(market, symbol, period, adjust, limit)
        if found:
            log.warning("所有实时 kline 源失败 [%s/%s]，返回 stale 缓存。", market, symbol)
            return KlineResult(
                bars=stale_payload["bars"],
                provider=stale_payload.get("provider", "cache"),
                cached=True,
                stale=True,
                fallback_chain=fallback_chain + [{"source": "stale_cache", "status": "ok"}],
                message="实时K线源暂时不可用，当前展示最近一次缓存数据",
                http_status=200,
            )

        detail = "\n".join(f"  - {e}" for e in errors)
        log.error("所有 kline 源均失败且无任何缓存 [%s/%s]", market, symbol)
        return KlineResult(
            bars=[],
            provider="none",
            fallback_chain=fallback_chain + [{"source": "stale_cache", "status": "no data"}],
            message=f"所有K线数据源均不可用，且无历史缓存数据。\n{detail}",
            http_status=503,
        )

    # =========================================================================
    # Agent 友好接口
    # =========================================================================

    def get_kline_for_agent(
        self,
        market: str,
        symbol: str,
        limit: int = 120,
        period: str = "daily",
        adjust: str = "qfq",
    ) -> list[dict]:
        """
        Agent 专用：尽最大努力返回 K线，失败抛出清晰异常。
        默认：前复权（qfq），最近 120 根。
        """
        r = self.get_kline(market, symbol, period, adjust, limit)
        if r.http_status != 200 or not r.bars:
            raise RuntimeError(r.message or f"Kline unavailable for {market}/{symbol}")
        return [
            {**bar, "provider": r.provider, "adjustment_requested": adjust}
            for bar in r.bars
        ]

    def get_quote_optional(
        self, market: str, symbol: str, *, observation_cutoff: datetime | None = None,
    ) -> dict | None:
        """
        Agent 专用：quote 成功则返回 dict，失败静默返回 None。
        不会抛出异常，不会中断 Agent 分析流程。
        """
        try:
            r = self.get_quote(market, symbol, observation_cutoff=observation_cutoff)
            if r.http_status == 200 and r.data:
                return {**r.data, "provider": r.provider, "cached": r.cached, "stale": r.stale}
            return None
        except Exception as exc:
            log.warning("get_quote_optional: failed [%s/%s]: %s", market, symbol, exc)
            return None

    def get_quote_for_agent(self, market: str, symbol: str) -> dict:
        """兼容旧接口：返回 quote data，503 时抛出 RuntimeError。"""
        r = self.get_quote(market, symbol)
        if r.http_status != 200:
            raise RuntimeError(r.message or f"Quote unavailable for {market}/{symbol}")
        return r.data


# ── 模块级单例 ────────────────────────────────────────────────────────────────

stock_data_service = StockDataService()
