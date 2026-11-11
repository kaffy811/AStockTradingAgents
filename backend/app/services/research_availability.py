"""Conservative availability timestamps for research evidence."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from app.services.report_period import REPORT_ID_REFERENCE, parse_report_period

_MARKET_ZONES = {"CN": "Asia/Shanghai", "HK": "Asia/Hong_Kong", "US": "America/New_York"}
_DATE_COMPACT = re.compile(r"\d{8}")
_HISTORICAL_REQUEST = re.compile(
    r"回测|前视偏差|历史时点|当时可知|point[ -]in[ -]time|backtest|"
    r"(?:截至|截止|以|假设.{0,6})(?:\s*20\d{2}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2})|"
    r"(?<!\d)20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}(?:日)?\s*(?:之前|当时|时点|收盘前|能否买|是否可以买)|"
    r"\bas[- ]of\s+20\d{2}[-/]\d{1,2}[-/]\d{1,2}",
    re.IGNORECASE,
)
_FINANCIAL_METRIC = re.compile(
    r"市盈率|市净率|市销率|净资产收益率|股息率|市值|营业总?收入|净利润|经营(?:活动)?(?:产生的)?现金流"
    r"|营业利润|利润总额|总资产|资产总计|每股收益|股东权益"
    r"|(?<![A-Z])(?:P/?E(?:[-_ ]?TTM)?|P/?B|P/?S|ROE(?:_WAA)?|ROA|EPS)(?![A-Z])",
    re.IGNORECASE,
)
_REPORT_WORD = re.compile(r"财报|报告期|年报|年度报告|中报|季报|季度报告|report", re.I)
_VALUATION_METRIC = re.compile(
    r"市盈率|市净率|市销率|估值|市值|(?<![A-Z])P/?[EBS](?:[-_ ]?TTM)?(?![A-Z])|\bvaluation\b",
    re.IGNORECASE,
)
_CALENDAR_DAY = re.compile(r"(?<!\d)20\d{2}(?:\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}|\d{4})(?!\d|\s*月)")
_HISTORICAL_SCOPE = re.compile(
    r"(?<![0-9])20[0-9]{2}(?:\s*年|[-/.][0-9]{1,2}(?![0-9])|[0-9]{4}(?![0-9]))"
    r"|(?<![0-9A-Z_.])20[0-9]{2}(?![0-9A-Z_.])"
    r"|(?<![0-9])20[0-9]{2}\s*Q[1-4](?![A-Z0-9])"
    r"|去年|前年|上(?:个)?(?:季度|月|周|星期|礼拜)|历史某日"
    r"|昨天|昨日|前天|前日|(?:上|前)(?:一个|一|个)交易日"
    r"|\b(?:yesterday|last (?:week|month|quarter|year)|"
    r"(?:last|previous|prior) (?:trading|market) (?:day|session)|previous week)\b",
    re.IGNORECASE,
)
_MARKET_WINDOW = re.compile(
    r"行情|收盘|开盘|盘后|盘中|股价|K\s*线|复权|涨跌|涨幅|跌幅|异动|成交量|成交额|"
    r"\b(?:EOD|quote|price|close|closed|closing|candlesticks?|adjusted)\b",
    re.IGNORECASE,
)
_RESEARCH_INTENT = re.compile(r"财务指标|估值|投资判断|当时|买卖|之前|走势|\b(?:valuation|as of|chart|trend)\b", re.I)
_TIME_REFERENCE = re.compile(r"当时|那(?:一天|一日|天|日)|该日|同(?:一天|一日|日)|\b(?:that day|at the time|same day)\b", re.I)
_FOLLOWUP = re.compile(r"^\s*(?:那|然后|接着|其|它|这只|该股|then\b|and\b)|呢[？?。\s]*$", re.I)
_CURRENT_WINDOW = re.compile(
    r"现在|当前|今天|最新|近期|最近|近\s*[0-9一二三四五六七八九十]+\s*(?:天|日|周|月)"
    r"|\b(?:current|latest|today|recent)\b",
    re.I,
)
HISTORICAL_UNAVAILABLE = "HISTORICAL_POINT_IN_TIME_UNAVAILABLE"
HISTORICAL_UNAVAILABLE_TEXT = "当前数据源未验证该历史时点的披露版本与行情可得性，不能据此复原当时判断或进行回测。可改为查询明确报告期的已披露资料。"


def is_report_period_query(query: str) -> bool:
    """Recognize an explicit report-period query independently of valuation routing."""
    text = unicodedata.normalize("NFKC", query or "")
    if _HISTORICAL_REQUEST.search(text) or (_CALENDAR_DAY.search(text) and "报告期" not in text):
        return False
    report_word = _REPORT_WORD.search(text)
    if not report_word and _VALUATION_METRIC.search(text):
        return False
    period = parse_report_period(text)
    return bool(period.conflict or period.report_type or (period.year and report_word))


def is_report_metric_query(query: str) -> bool:
    return is_report_period_query(query) and bool(_FINANCIAL_METRIC.search(unicodedata.normalize("NFKC", query)))


def is_market_time_followup(query: str) -> bool:
    text = unicodedata.normalize("NFKC", query or "")
    return (
        bool(_FOLLOWUP.search(text))
        and bool(_MARKET_WINDOW.search(text) or _FINANCIAL_METRIC.search(text) or _RESEARCH_INTENT.search(text))
        and not _CURRENT_WINDOW.search(text)
        and not is_report_period_query(text)
    )


def requests_historical_decision(query: str, *, previous_query: str = "") -> bool:
    text = unicodedata.normalize("NFKC", query or "")
    if _HISTORICAL_REQUEST.search(text):
        return True
    market_window = _MARKET_WINDOW.search(text)
    if not (market_window or _RESEARCH_INTENT.search(text) or _FINANCIAL_METRIC.search(text)):
        return False
    if is_report_period_query(text) and not market_window:
        return False
    if _HISTORICAL_SCOPE.search(REPORT_ID_REFERENCE.sub("", text)) or _TIME_REFERENCE.search(text):
        return True
    if previous_query and is_market_time_followup(text):
        previous = REPORT_ID_REFERENCE.sub("", unicodedata.normalize("NFKC", previous_query))
        return requests_historical_decision(previous) or (
            bool(_HISTORICAL_SCOPE.search(previous)) and not is_report_period_query(previous)
        )
    return False


def availability_timestamp(raw: object, market: str | None = None) -> datetime | None:
    """Treat date-only values as visible only after that market's full day."""
    zone = ZoneInfo(_MARKET_ZONES.get(str(market).upper(), "Asia/Shanghai"))
    if isinstance(raw, datetime):
        value = raw
    elif isinstance(raw, date):
        value = datetime.combine(raw, time.max, tzinfo=zone)
    elif isinstance(raw, str):
        try:
            token = raw.strip()
            if _DATE_COMPACT.fullmatch(token):
                value = datetime.combine(datetime.strptime(token, "%Y%m%d").date(), time.max, tzinfo=zone)
            elif len(token) == 10:
                value = datetime.combine(date.fromisoformat(token), time.max, tzinfo=zone)
            else:
                value = datetime.fromisoformat(token)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    try:
        return (value if value.tzinfo is not None else value.replace(tzinfo=zone)).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def document_available_at(metadata: dict, published_at: object, market: str | None = None) -> datetime | None:
    """A document and its specific revision must both be available."""
    candidates = [published_at, metadata.get("available_at"), metadata.get("revision_available_at")]
    supplied = [raw for raw in candidates if raw is not None and raw != ""]
    timestamps = [availability_timestamp(raw, market) for raw in supplied]
    if not timestamps or any(ts is None for ts in timestamps):
        return None
    return max(ts for ts in timestamps if ts is not None)


def available_research_chunks(
    chunks: list[dict], cutoff: datetime, *, market: str | None = None,
) -> list[dict]:
    """Remove future or malformed timestamps from LLM context before prompting."""
    visible = []
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        meta = chunk.get("metadata") if isinstance(chunk.get("metadata"), dict) else {}
        meta = {**meta, **{k: chunk[k] for k in ("available_at", "revision_available_at") if k in chunk}}
        published = chunk.get("published_at") or meta.get("published_at")
        has_time = bool(published or meta.get("available_at") or meta.get("revision_available_at"))
        timestamp = document_available_at(meta, published, chunk.get("market") or market)
        if (timestamp is None and has_time) or (timestamp is not None and timestamp > cutoff):
            continue
        visible.append(chunk)
    return visible
