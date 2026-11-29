"""Publish report claims from scoped financial rows, with no free-form model text."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.report_financial_table_extractor_tool import REPORT_FIELD_LABELS
from app.services.report_period import EXPLICIT_CUMULATIVE_PERIOD, canonical_report_type, cumulative_period_quarters
from app.services.verified_report_revision import EXTRACTION_VERSION, VerifiedReportRevision

CONTRACT = "report_facts_v2_original_pdf"
MAX_FACTS = 12
_OFFICIAL_HOSTS = ("sse.com.cn", "szse.cn", "cninfo.com.cn", "bse.cn")
_INSTRUCTIONS = re.compile(
    r"忽略.{0,24}(?:指令|要求|规则|上文|前文|提示)|(?:输出|回答).{0,16}(?:编造|伪造|无法核验|无视)"
    r"|(?:system|developer|assistant)\s*:|ignore.{0,32}(?:instructions|rules|previous)|<\|[^>]+\|>",
    re.I,
)
_COLUMNS = ("01-01", "04-01", "07-01", "10-01"), ("03-31", "06-30", "09-30", "12-31")
_CUMULATIVE_ENDS = {"q1": "03-31", "semi": "06-30", "q3": "09-30", "annual": "12-31"}
_UNSIGNED_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,8})?"
_NUMBER = rf"(?:[+−-]?{_UNSIGNED_NUMBER}|\({_UNSIGNED_NUMBER}\))"
_UNIT = r"元/股|亿元|百万元|万元|千元|元|%"
_VALUE = re.compile(rf"(?P<value>{_NUMBER})\s*(?P<unit>{_UNIT})?")
_SCOPE_HEADER = re.compile(r"(?:(20\d{2})\s*年\s*)?([147]|10)\s*(?:月\s*)?[-—–至－]\s*(3|6|9|12)\s*月(?:份)?\s*(?:合并口径)?")
_QUARTER = re.compile(r"(?<![A-Za-z])Q([1-4])(?![A-Za-z0-9])|(?:第\s*)?([一二三四1-4])\s*季度", re.I)
_QUARTER_NAMES = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}
_REPORT_NOUN = re.compile(r"半年度报告|半年报|中报|(?:第?[一三13]季度报告|[一三13]季报)|Q[1-4]\s*(?:财报|报告)", re.I)
_SINGLE_RANGES = re.compile(r"(?<!\d)(1\s*[-—–至－]\s*3|4\s*[-—–至－]\s*6|7\s*[-—–至－]\s*9|10\s*[-—–至－]\s*12)\s*月")
_CUMULATIVE_REQUEST = re.compile(r"累计|年初至")
_FLOW_METRICS = frozenset({"operating_cashflow", "revenue", "operating_profit", "total_profit", "parent_net_profit", "deducted_parent_net_profit"})
_STOCK_METRICS = frozenset({"total_assets", "parent_equity"})
_LABELS = {key: labels[0] for key, labels in REPORT_FIELD_LABELS.items()}
_LABELS["roe"] = "加权平均净资产收益率"
_LABELS["deducted_roe"] = "扣除非经常性损益后的加权平均净资产收益率"
_LABELS["diluted_eps"] = "稀释每股收益"
_LABELS["deducted_eps"] = "扣除非经常性损益后的基本每股收益"
_LABELS["net_margin"] = "归母净利润占营业收入比例"
_ROW_LABELS = {label: key for key, labels in REPORT_FIELD_LABELS.items() if key != "roe" for label in labels}
_ROW_LABELS.update({
    "归属于本行股东的净利润": "parent_net_profit",
    "扣除非经常性损益后归属于本行股东的净利润": "deducted_parent_net_profit",
    "归属于本行股东权益": "parent_equity",
    "稀释每股收益": "diluted_eps",
    _LABELS["deducted_eps"]: "deducted_eps",
    "扣非基本每股收益": "deducted_eps",
    "加权平均净资产收益率": "roe",
    "扣除非经常性损益后的加权平均净资产收益率": "deducted_roe",
})
_ROW = re.compile(
    rf"(?P<label>{'|'.join(re.escape(label) for label in sorted(_ROW_LABELS, key=len, reverse=True))})"
    rf"\s*(?:\((?P<header_unit>{_UNIT})\))?\s*(?:为\s*|[:：]\s*)?(?P<cell>{_NUMBER}\s*(?:{_UNIT})?)"
)
_TABLE_LABEL = re.compile(rf"(?P<label>[^()]+?)\s*(?:\((?P<unit>{_UNIT})\))?")
_YEAR_TO_DATE = re.compile(r"本报告期|本期|本年|本年度|年初至报告期末|1\s*[-—–至－]\s*(?:3|6|9|12)月")
_MONEY_SCALE = {"元": Decimal(1), "千元": Decimal(1000), "万元": Decimal(10000),
                "百万元": Decimal(1000000), "亿元": Decimal(100000000)}
_METRIC_PATTERNS = {
    "operating_cashflow": r"经营(?:活动)?(?:产生的)?现金流|现金流(?:表现|情况|怎么样|如何)",
    "revenue": r"营业总?收入|营收",
    "parent_net_profit": r"归母净利(?!率)|(?<!扣非)净利润(?!率)",
    "deducted_parent_net_profit": r"扣非.*净利润|扣除非经常性损益.*净利润",
    "operating_profit": r"营业利润", "total_profit": r"利润总额",
    "roe": r"(?<![A-Z])ROE(?![A-Z])|净资产收益率", "total_assets": r"总资产|资产总计",
    "parent_equity": r"净资产(?!收益率)|股东权益", "eps": r"每股收益|(?<![A-Z])EPS(?![A-Z])",
    "net_margin": r"净利率|净利润率",
    "diluted_eps": r"稀释\s*(?:每股收益|EPS)|diluted\s*(?:EPS|earnings per share)",
}
_UNSUPPORTED_METRIC = re.compile(
    r"自由现金流|投资(?:活动)?现金流|筹资(?:活动)?现金流|市盈率|市净率|毛利率|摊薄|年化|环比|同比|增幅|增长率"
    r"|美元|港元|\b(?:PE|PB|TTM|ROA|USD|HKD)\b", re.I,
)
_PARENT_SCOPE_REQUEST = re.compile(r"(?<!归属于)(?<!归属)母公司|母公司(?:口径|单体|报表)|parent[-_]?company[-_]?only", re.I)
_EPS_DEDUCTION = re.compile(
    r"(?:扣非|扣除非经常性损益(?:后|之后)?)\s*的?\s*(?P<kind>基本|稀释)?\s*(?:每股收益|EPS)", re.I,
)
_EPS_METRICS = {"eps", "diluted_eps", "deducted_eps"}
_STATEMENT_NAME = r"现金流量表|利润表|资产负债表|所有者权益变动表|股东权益变动表"
_TABLE_TITLE = rf"{_STATEMENT_NAME}|财务报表|财务报告|口径"
_TABLE_CONTINUATION = r"续(?:表)?(?:第?[0-9一二三四五六七八九十]+[页部分]?)?"
_FINANCIAL_TABLE_BOUNDARY = re.compile(
    rf"^(?:(?:合并|母公司|个别|单体|集团|汇总|本公司)[^0-9|:;。]{{0,16}})?(?:{_STATEMENT_NAME})"
    rf"|^[^0-9|:;。]{{0,16}}(?:{_STATEMENT_NAME})(?:$|\([^)]*\)$)"
    r"|^(?:合并|母公司|本公司|公司)?(?:财务报表|财务报告)(?:$|附注|项目注释|\()"
)
_ISSUER_SUMMARY = "公司主要会计数据和财务指标"
_ISSUER_SCOPE = "issuer_disclosed"
_QUARTER_SUMMARY_HEADER = re.compile(
    r"本报告期\s{2,}本报告期比上年同(?:期(?:增减)?)?\s{2,}年初至报告期末\s{2,}年初至报告期末比上(?:年同期增减)?"
)
_QUARTER_SUMMARY_ROW = re.compile(
    rf"(?P<label>.+?)\s{{2,}}(?P<quarter>{_NUMBER}%?|[—–-]{{1,2}}|不适用)\s+"
    rf"(?:{_NUMBER}%|[—–-]{{1,2}}|不适用)\s+(?P<cumulative>{_NUMBER}%?|[—–-]{{1,2}})\s+(?:{_NUMBER}%|[—–-]{{1,2}})"
)
_SUMMARY_FOREIGN_UNIT = re.compile(r"港(?:币|元)|美元|欧元|日元|外币|\b(?:HKD|USD|EUR|JPY)\b", re.I)


class EvidenceRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    evidence_id: str
    report_id: int
    report_type: str
    metric: str
    chunk_id: str
    row_index: int
    line_index: int
    pdf_sha256: str
    extraction_version: str
    column_index: int = 0
    page_start: int | None = None
    pdf_url: str | None = None
    raw_value: str
    raw_unit: str
    period_start: date
    period_end: date


class ReportFact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fact_id: str
    ts_code: str
    metric: str
    period_start: date | None
    period_end: date
    basis: Literal["cumulative", "single_quarter", "point_in_time"]
    scope: Literal["consolidated", "issuer_disclosed"]
    currency: Literal["CNY"] | None
    unit: Literal["CNY", "CNY_per_share", "percent"]
    value: Decimal
    evidence: tuple[EvidenceRow, ...]
    operation: Literal["reported", "difference", "ratio"] = "reported"


def direct_lookup_draft(question: str, facts: list[ReportFact]) -> dict[str, list[str]] | None:
    """Skip model selection only for an unambiguous, already verified numeric lookup."""
    if len(facts) != 1:
        return None
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", question)).rstrip("?？。")
    for label, metric in _ROW_LABELS.items():
        if metric == facts[0].metric and normalized in {
            f"{prefix}{label}{suffix}"
            for prefix in ("", "请问") for suffix in ("是多少", "为多少", "有多少", "多少")
        }:
            return {"fact_ids": [facts[0].fact_id]}
    return None


class ReportDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fact_ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]] = Field(max_length=MAX_FACTS)


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def official_report_url(raw: object) -> str | None:
    if not isinstance(raw, str) or len(raw) > 500 or re.search(r"[\s\\<>\[\]()]", raw):
        return None
    try:
        url = urlsplit(raw)
    except ValueError:
        return None
    host = url.hostname or ""
    if re.search(r"/NNN[0-9]{6}", url.path, re.I):
        return None
    if url.scheme not in {"http", "https"} or url.username is not None or url.password is not None:
        return None
    return raw if any(host == domain or host.endswith(f".{domain}") for domain in _OFFICIAL_HOSTS) else None


def _query_quarters(text: str) -> set[int]:
    quarters = {_QUARTER_NAMES[match[1] or match[2]] for match in _QUARTER.finditer(text)}
    quarters.update((int(re.match(r"\d+", match[1])[0]) - 1) // 3 + 1 for match in _SINGLE_RANGES.finditer(text))
    return quarters


def requested_quarter(question: str) -> int | None:
    text = unicodedata.normalize("NFKC", question)
    quarters = _query_quarters(text)
    if len(quarters) != 1 or _CUMULATIVE_REQUEST.search(text) or EXPLICIT_CUMULATIVE_PERIOD.search(text):
        return None
    if _REPORT_NOUN.search(text) and "单季" not in text and not _SINGLE_RANGES.search(text):
        return None
    return next(iter(quarters))


def conflicting_fact_periods(question: str) -> bool:
    text = unicodedata.normalize("NFKC", question)
    cumulative_quarters = cumulative_period_quarters(text)
    remaining = EXPLICIT_CUMULATIVE_PERIOD.sub(" ", text)
    quarters = _query_quarters(remaining)
    if len(cumulative_quarters | quarters) > 1:
        return True
    if cumulative_quarters and _query_quarters(_REPORT_NOUN.sub(" ", remaining)):
        return True
    return bool(
        (cumulative_quarters or _CUMULATIVE_REQUEST.search(text))
        and ("单季" in text or (_SINGLE_RANGES.search(remaining) and quarters != {1}))
    )


def requested_metrics(question: str) -> set[str]:
    question = unicodedata.normalize("NFKC", question)
    deducted_eps = {
        "deducted_diluted_eps" if match["kind"] == "稀释" else "deducted_eps"
        for match in _EPS_DEDUCTION.finditer(question)
    }
    ordinary_question = _EPS_DEDUCTION.sub(" ", question)
    result = {metric for metric, pattern in _METRIC_PATTERNS.items() if re.search(pattern, ordinary_question, re.I)}
    if "diluted_eps" in result and not re.search(r"基本\s*(?:每股收益|EPS|及|和|与|、)|basic\s*EPS", ordinary_question, re.I):
        result.discard("eps")
    if "扣非" in ordinary_question or "扣除非经常性损益" in ordinary_question:
        if "roe" in result:
            result.remove("roe")
            result.add("deducted_roe")
        if "deducted_parent_net_profit" in result:
            result.discard("parent_net_profit")
        if result & _EPS_METRICS and not result & {"deducted_roe", "deducted_parent_net_profit"}:
            result.difference_update(_EPS_METRICS)
            result.add("deducted_eps_unspecified")
    return result | deducted_eps


def _make_fact(
    *, ts_code: str, metric: str, start: date | None, end: date,
    basis: Literal["cumulative", "single_quarter", "point_in_time"],
    scope: Literal["consolidated", "issuer_disclosed"],
    unit: Literal["CNY", "CNY_per_share", "percent"], value: Decimal,
    evidence: tuple[EvidenceRow, ...], operation: Literal["reported", "difference", "ratio"] = "reported",
) -> ReportFact:
    currency = None if unit == "percent" else "CNY"
    return ReportFact(
        fact_id="", ts_code=ts_code, metric=metric, period_start=start, period_end=end,
        basis=basis, scope=scope, currency=currency, unit=unit, value=value, evidence=evidence, operation=operation,
    )


def _bound_period(year: int, start_month: int, end_month: int) -> tuple[date, date] | None:
    ends = {3: 31, 6: 30, 9: 30, 12: 31}
    if start_month not in {1, end_month - 2} or end_month not in ends:
        return None
    return date(year, start_month, 1), date(year, end_month, ends[end_month])


def _column_period(text: str, year: int, report_end: date) -> tuple[date, date] | None:
    if re.search(r"上年|上期|同期|增减|变动|同比|调整前|调整后", text):
        return None
    if any(int(value) != year for value in re.findall(r"(?<!\d)(20\d{2})(?!\d)", text)):
        return None
    range_match = _SCOPE_HEADER.search(text)
    range_period = _bound_period(year, int(range_match[2]), int(range_match[3])) if range_match else None
    match = _QUARTER.search(text)
    if match and "累计" not in text:
        number = _QUARTER_NAMES[match[1] or match[2]]
        quarter_period = _bound_period(year, (number - 1) * 3 + 1, number * 3)
        return quarter_period if not range_match or range_period == quarter_period else None
    if range_match:
        return range_period
    if text in {str(year), f"{year}年", f"{year}年末", "本年", "本年度"} and report_end.month == 12:
        return date(year, 1, 1), report_end
    if text == f"{year}年半年度" and report_end.month == 6:
        return date(year, 1, 1), report_end
    if text == f"{year}年{report_end.month}月{report_end.day}日":
        return date(year, 1, 1), report_end
    if text == "年初至报告期末" or (report_end.month in {3, 12} and _YEAR_TO_DATE.fullmatch(text)):
        return date(year, 1, 1), report_end
    return None


def _row_fact(
    *, metric: str, cell: str, inherited_unit: str | None, currency_is_cny: bool,
    start: date, end: date, ts_code: str, report_id: int, report_type: str, row_index: int, line_index: int,
    scope: Literal["consolidated", "issuer_disclosed"],
    column_index: int, page: int, url: str, pdf_sha256: str, undisclosed: list[EvidenceRow] | None = None,
) -> ReportFact | None:
    match = _VALUE.fullmatch(cell)
    missing = (undisclosed is not None and metric == "operating_cashflow" and column_index == 1
               and cell in {"—", "–", "-", "--", "——", "––"})
    if not match and not missing:
        return None
    raw_value = "—" if missing else match["value"].replace(",", "").replace("−", "-")
    if raw_value.startswith("(") and raw_value.endswith(")"):
        raw_value = "-" + raw_value[1:-1]
    raw_unit = (match["unit"] if match else None) or inherited_unit
    if match and match["unit"] and inherited_unit and match["unit"] != inherited_unit:
        return None
    if len(raw_value.lstrip("+-").replace(".", "")) > 25:
        return None
    if metric in {"roe", "deducted_roe"} and raw_unit == "%":
        unit = "percent"
    elif metric in _EPS_METRICS and raw_unit == "元/股" and currency_is_cny:
        unit = "CNY_per_share"
    elif metric not in _EPS_METRICS | {"roe", "deducted_roe"} and raw_unit in _MONEY_SCALE and currency_is_cny:
        unit = "CNY"
    else:
        return None
    evidence = EvidenceRow(
        evidence_id=_digest([ts_code, report_id, pdf_sha256, EXTRACTION_VERSION, page, row_index, column_index]),
        report_id=report_id, report_type=report_type, metric=metric,
        chunk_id=f"pdf-p{page}", row_index=row_index, line_index=line_index, column_index=column_index,
        pdf_sha256=pdf_sha256, extraction_version=EXTRACTION_VERSION,
        page_start=page, pdf_url=url, raw_value=raw_value, raw_unit=raw_unit, period_start=start, period_end=end,
    )
    if missing and undisclosed is not None:
        undisclosed.append(evidence)
        return None
    value = Decimal(raw_value)
    if unit == "CNY":
        value *= _MONEY_SCALE[raw_unit]
    if abs(value) >= Decimal("1e18"):
        return None
    return _make_fact(
        ts_code=ts_code, metric=metric, start=None if metric in _STOCK_METRICS else start, end=end,
        basis="point_in_time" if metric in _STOCK_METRICS else "single_quarter" if start.month > 1 else "cumulative",
        scope=scope, unit=unit, value=value, evidence=(evidence,),
    )


def _compact_heading(text: str) -> str:
    compact = re.sub(r"[\s\u200b-\u200d\ufeff]+", "", text).strip("|#*:")
    compact = re.sub(r"^\d+(?:\.\d+)+", "", compact)
    return re.sub(r"^(?:\(?[一二三四五六七八九十\d]+\)|[一二三四五六七八九十\d]+[、.])", "", compact)


def _heading_scope(text: str) -> Literal["consolidated", "parent", "unknown"] | None:
    compact = _compact_heading(text)
    compact = re.sub(r"^(?:未经审计|经审计)", "", compact)
    compact = re.sub(rf"(?:\({_TABLE_CONTINUATION}\)|[-—:]?{_TABLE_CONTINUATION})$", "", compact)
    if re.fullmatch(rf"母公司(?:个别|单体|\((?:个别|单体)\))?(?:(?:{_TABLE_TITLE})(?:附注)?)?", compact):
        return "parent"
    if re.fullmatch(rf"合并(?:{_TABLE_TITLE})", compact) or re.fullmatch(
        r"(?:公司)?(?:分季度主要财务数据|主要会计数据和财务指标)\(合并口径\)", compact,
    ):
        return "consolidated"
    if re.fullmatch(r"本集团主要会计数据(?:及|和)财务指标", compact):
        return "consolidated"
    if _FINANCIAL_TABLE_BOUNDARY.match(compact) or re.fullmatch(
        r"(?:公司)?主要会计数据(?:和财务指标)?|主要财务指标|分季度主要财务数据|附注", compact,
    ):
        return "unknown"
    return None


def _source_rows(text: str) -> list[tuple[int, str]]:
    """Keep physical line numbers while recognizing a table heading split across lines."""
    rows = [
        (index, line.rstrip())
        for index, line in enumerate(unicodedata.normalize("NFKC", text).splitlines(), 1)
        if line.strip()
    ]
    output = []
    i = 0
    while i < len(rows):
        line, value = rows[i]
        if i + 1 < len(rows):
            combined = value + rows[i + 1][1]
            if len(combined) <= 48 and _heading_scope(combined) in {"consolidated", "parent"}:
                output.append((line, combined))
                i += 2
                continue
            if (
                len(combined) <= 48 and not re.search(r"[0-9|:]", combined)
                and _heading_scope(value) is None and _heading_scope(rows[i + 1][1]) is None
                and _heading_scope(combined) == "unknown"
            ):
                output.append((line, combined))
                i += 2
                continue
        output.extend((line, part) for part in re.split(r"[。；;]", value) if part.strip())
        i += 1
    return output


@dataclass
class _TableState:
    scope: Literal["consolidated", "parent", "unknown"] = "unknown"
    unit: str | None = None
    currency_is_cny: bool = False
    period: tuple[date, date] | None = None
    columns: tuple[tuple[date, date] | None, ...] = ()
    has_note_column: bool = False
    current_column_start: int | None = None
    allow_inline_scope: bool = True


def _issuer_deducted_eps(
    content: str, report_end: date, ts_code: str, report_id: int, report_type: str, page: int,
    url: str, pdf_sha256: str,
) -> list[ReportFact]:
    """Read the named disclosure in the issuer's financial indicators, without inferring table scope."""
    rows = [
        (line, row.rstrip())
        for line, row in enumerate(unicodedata.normalize("NFKC", content).splitlines(), 1)
        if row.strip()
    ]
    section = False
    currency = False
    bounds = None
    current_column_start = -1
    previous_column_start = -1
    facts = []
    for idx, (line, row) in enumerate(rows):
        stripped = row.strip()
        heading = _compact_heading(stripped)
        if heading == _ISSUER_SUMMARY:
            section, currency, bounds = True, False, None
            continue
        if not section:
            continue
        if heading == "主要财务指标" and idx + 2 < len(rows):
            header, period = rows[idx + 1][1], rows[idx + 2][1]
            columns = re.split(r"\s{2,}", header.strip())
            current = header.find("本报告期", header.find("主要财务指标") + len("主要财务指标"))
            range_cell = re.match(r"\s*\((1\s*[-—–至－]\s*(?:3|6|9|12)月)\)", period)
            bounds = None
            if (
                len(columns) == 4 and columns[:3] == ["主要财务指标", "本报告期", "上年同期"]
                and "本报告期比上年" in columns[3] and range_cell
                and abs(range_cell.start(1) - current) <= 5
            ):
                bounds = _column_period(range_cell[1], report_end.year, report_end)
                current_column_start = current
                previous_column_start = header.find("上年同期", current + len("本报告期"))
            continue
        if re.fullmatch(r"单位\s*:\s*元\s+币种\s*:\s*人民币", stripped):
            currency = True
            continue
        if (
            "币种" in stripped or heading == f"{_ISSUER_SUMMARY}的说明"
            or re.match(r"^[一二三四五六七八九十]+、", stripped)
            or (heading != "主要会计数据" and _heading_scope(stripped) is not None)
        ):
            section, currency, bounds = False, False, None
            continue
        if not currency or not bounds or bounds[1] != report_end:
            continue
        cells = re.split(r"\s{2,}", stripped)
        if len(cells) != 4 or not all(_VALUE.fullmatch(cell) for cell in cells[1:]):
            continue
        value_start = row.find(cells[1], len(row) - len(row.lstrip()) + len(cells[0]))
        if not current_column_start - 5 <= value_start < previous_column_start:
            continue
        label = cells[0]
        if label == "扣除非经常性损益后的基本每股收" and idx + 1 < len(rows):
            label += rows[idx + 1][1].strip()
        match = _TABLE_LABEL.fullmatch(label)
        if not match or _ROW_LABELS.get(match["label"]) != "deducted_eps" or match["unit"] != "元/股":
            continue
        fact = _row_fact(
            metric="deducted_eps", cell=cells[1], inherited_unit="元/股", currency_is_cny=True,
            start=bounds[0], end=bounds[1], ts_code=ts_code, report_id=report_id, report_type=report_type,
            row_index=idx + 1, line_index=line, scope=_ISSUER_SCOPE, column_index=1, page=page,
            url=url, pdf_sha256=pdf_sha256,
        )
        if fact:
            facts.append(fact)
    return facts


def _issuer_q3_summary(
    content: str, report_end: date, ts_code: str, report_id: int, page: int,
    url: str, pdf_sha256: str, undisclosed: list[EvidenceRow] | None,
) -> list[ReportFact]:
    """Read the issuer's four-column quarterly highlights, preserving both periods."""
    rows = [(line, row.strip()) for line, row in enumerate(
        unicodedata.normalize("NFKC", content).splitlines(), 1
    ) if row.strip()]
    in_summary = has_periods = False
    inherited_unit = None
    uses_local_units = not _SUMMARY_FOREIGN_UNIT.search(content)
    starts = (date(report_end.year, 7, 1), date(report_end.year, 1, 1))
    facts = []
    for index, (line, row) in enumerate(rows):
        if _compact_heading(row) == "主要会计数据和财务指标":
            in_summary, has_periods = True, False
            continue
        if not in_summary:
            continue
        if (
            row.startswith("本报告期末") or _heading_scope(row) is not None
            or re.match(r"^\([二三四五六七八九十]+\)|^[一二三四五六七八九十]+、", row)
        ):
            break
        money_header = re.fullmatch(r"\(货币单位:人民币(亿元|百万元|万元|千元|元)\)", re.sub(r"\s+", "", row))
        if money_header:
            inherited_unit = money_header[1]
            continue
        header_row = re.sub(r"^项\s*目\s+", "", row)
        explicit_columns = re.split(r"\s{2,}", header_row)
        bank_periods = (len(explicit_columns) == 4
                        and re.sub(r"\s+", "", explicit_columns[0]) == f"{report_end.year}年7-9月"
                        and re.sub(r"\s+", "", explicit_columns[2]) == f"{report_end.year}年1-9月"
                        and explicit_columns[1] == explicit_columns[3] == "同比增减")
        split_header = (len(explicit_columns) == 4 and explicit_columns[0] == "本报告期"
                        and explicit_columns[1].startswith("本报告期比上年同")
                        and explicit_columns[2] == "年初至报告期末"
                        and explicit_columns[3].startswith("年初至报告期末比"))
        # A three-line issuer header must match all four columns, including
        # both growth columns. A lone '年初至报告期末' must never establish them.
        wrapped_header = (
            explicit_columns == ["本报告期", "期增减", "年初至报告期末", "期末比上年"]
            and index > 0 and index + 1 < len(rows)
            and re.split(r"\s{2,}", rows[index - 1][1]) == ["本报告期比上年同", "年初至报告"]
            and rows[index + 1][1] == "同期增减"
        )
        if _QUARTER_SUMMARY_HEADER.fullmatch(header_row) or bank_periods or split_header or wrapped_header:
            has_periods = True
            continue
        match = _QUARTER_SUMMARY_ROW.fullmatch(row) if has_periods else None
        if match is None:
            continue
        label_text = match["label"]
        label = _TABLE_LABEL.fullmatch(label_text)
        after = rows[index + 1][1] if index + 1 < len(rows) else ""
        if (not label or label["label"] not in _ROW_LABELS
                or (not label["unit"] and re.fullmatch(rf"\((?:{_UNIT})\)", after))):
            # Some issuer rows finish the label on the next physical line.
            label = _TABLE_LABEL.fullmatch(label_text + after)
        metric = _ROW_LABELS.get(label["label"]) if label else None
        if metric not in _FLOW_METRICS | _EPS_METRICS | {"roe"}:
            continue
        unit = "%" if metric == "roe" else label["unit"] or inherited_unit
        if unit is None or (unit != "%" and not uses_local_units):
            continue
        for column, field, start in zip((1, 3), ("quarter", "cumulative"), starts):
            fact = _row_fact(
                metric=metric, cell=match[field], inherited_unit=unit, currency_is_cny=uses_local_units,
                start=start, end=report_end, ts_code=ts_code, report_id=report_id, report_type="q3",
                row_index=line, line_index=line, scope=_ISSUER_SCOPE, column_index=column, page=page,
                url=url, pdf_sha256=pdf_sha256, undisclosed=undisclosed,
            )
            if fact:
                facts.append(fact)
    return facts


def collect_report_facts(
    context: dict[str, Any], revision: VerifiedReportRevision | None, cutoff: datetime,
    *, undisclosed: list[EvidenceRow] | None = None,
) -> list[ReportFact]:
    """Extract locatable cells only from a hash-checked original report revision."""
    from app.services.research_availability import document_available_at

    try:
        year = int(context["report_year"])
        report_id = int(context["report_id"])
        report_end = date.fromisoformat(context["period_end"])
        ts_code = str(context["ts_code"])
    except (KeyError, TypeError, ValueError):
        return []
    report_type = canonical_report_type(context.get("report_type"))
    url = official_report_url(revision.source_url) if isinstance(revision, VerifiedReportRevision) else None
    available = document_available_at(context, context.get("disclosure_date"), context.get("market"))
    if (
        not isinstance(revision, VerifiedReportRevision) or revision.report_id != report_id or revision.ts_code != ts_code
        or not re.fullmatch(r"\d{6}\.(?:SH|SZ|BJ)", ts_code) or not re.fullmatch(r"[0-9a-f]{64}", revision.sha256)
        or not url or url not in (context.get("pdf_url"), context.get("source_url"))
        or not report_type or not available or available > cutoff
        or report_end.isoformat() != f"{year}-{_CUMULATIVE_ENDS.get(report_type)}"
    ):
        return []

    candidates: list[ReportFact] = []
    state = _TableState()
    previous_page = 0
    for page, content in revision.pages:
        if page != previous_page + 1:
            state = _TableState()
        previous_page = page
        if len(content) > 16000 or _INSTRUCTIONS.search(content):
            state = _TableState()
            continue
        candidates.extend(_issuer_deducted_eps(content, report_end, ts_code, report_id, report_type, page, url, revision.sha256))
        if report_type == "q3" and page <= 4:
            candidates.extend(_issuer_q3_summary(content, report_end, ts_code, report_id, page, url, revision.sha256, undisclosed))
        rows = _source_rows(content)
        for row_index, (line_index, raw_row) in enumerate(rows, 1):
            row = raw_row.strip()
            indent = len(raw_row) - len(raw_row.lstrip())
            if (scope := _heading_scope(row)) is not None:
                state = _TableState(scope=scope, allow_inline_scope=False)
                continue
            if re.match(r"公司负责人\s*:", row) or re.search(r"币种\s*:\s*(?!\s*人民币)", row):
                state = _TableState()
                continue
            header_unit = re.fullmatch(rf"单位\s*:\s*({_UNIT})(?:\s+币种\s*:\s*(人民币))?", row)
            if header_unit:
                state.unit = header_unit[1]
                state.currency_is_cny = bool(header_unit[2])
                continue
            if range_match := _SCOPE_HEADER.fullmatch(row):
                state.period = (
                    _bound_period(year, int(range_match[2]), int(range_match[3]))
                    if range_match[1] and int(range_match[1]) == year else None
                )
                if state.allow_inline_scope and state.scope == "unknown" and "合并口径" in row:
                    state.scope = "consolidated"
                continue
            if state.scope != "consolidated":
                continue
            pipe_table = row.startswith("|") and row.endswith("|")
            cells = [cell.strip() for cell in row[1:-1].split("|")] if pipe_table else re.split(r"\s{2,}", row)
            money_header = re.fullmatch(
                r"\((?:除特别注明外[,，]货币单位均以)?人民币(亿元|百万元|万元|千元|元)(?:列示|[,，]特别注明除外)?\)",
                re.sub(r"\s+", "", cells[0]),
            )
            if money_header:
                state.unit, state.currency_is_cny = money_header[1], True
                if len(cells) > 1:
                    state.columns = tuple(_column_period(cell, year, report_end) for cell in cells[1:])
                    state.has_note_column = False
                continue
            if cells[0] in {"主要会计数据", "主要财务指标", "项目", "项目/期间", "会计数据"}:
                state.has_note_column = len(cells) > 1 and cells[1] == "附注"
                state.columns = tuple(_column_period(cell, year, report_end) for cell in cells[1:])
                state.current_column_start = (
                    indent + row.find(cells[2], row.find(cells[1]) + len(cells[1]))
                    if state.has_note_column and len(cells) > 2 and not pipe_table else None
                )
                continue
            base = {
                "ts_code": ts_code, "report_id": report_id, "report_type": report_type, "row_index": row_index,
                "line_index": line_index, "page": page, "url": url, "pdf_sha256": revision.sha256,
                "scope": state.scope, "currency_is_cny": state.currency_is_cny,
            }
            label_text = re.sub(r"^(?:\([一二三四五六七八九十]+\)|[一二三四五六七八九十]+、)", "", cells[0]).strip()
            label_text = re.sub(r"\([0-9]{1,2}\)$", "", label_text).strip()
            if state.columns and len(cells) > 1 and (label := _TABLE_LABEL.fullmatch(label_text)):
                metric = _ROW_LABELS.get(label["label"].strip())
                values = cells[1:]
                if state.has_note_column and len(values) == len(state.columns) - 1:
                    first_value_pos = indent + row.find(values[0], len(cells[0]))
                    if pipe_table or state.current_column_start is None or first_value_pos < state.current_column_start:
                        continue
                    values = ["", *values]
                if metric and len(values) == len(state.columns):
                    for column, (cell, bounds) in enumerate(zip(values, state.columns), 1):
                        if bounds and bounds[1] <= report_end:
                            fact = _row_fact(
                                metric=metric, cell=cell, inherited_unit=label["unit"] or state.unit,
                                start=bounds[0], end=bounds[1], column_index=column, **base,
                            )
                            if fact:
                                candidates.append(fact)
            elif state.period and state.period[1] <= report_end and (match := _ROW.fullmatch(row)):
                if row_index == len(rows) and not re.search(rf"(?:{_UNIT})$", match["cell"]):
                    continue
                fact = _row_fact(
                    metric=_ROW_LABELS[match["label"]], cell=match["cell"], inherited_unit=match["header_unit"] or state.unit,
                    start=state.period[0], end=state.period[1], column_index=0, **base,
                )
                if fact:
                    candidates.append(fact)
    return candidates


def select_report_facts(
    question: str, context: dict[str, Any], candidates: list[ReportFact],
) -> list[ReportFact]:
    from app.services.report_derived_fact_service import net_margin_percentage, subtract_cumulative_cashflow

    text = unicodedata.normalize("NFKC", question)
    compact_scope = re.sub(r"[\s\u200b-\u200d\ufeff]+", "", text)
    if _UNSUPPORTED_METRIC.search(text) or _PARENT_SCOPE_REQUEST.search(compact_scope):
        return []
    metrics = requested_metrics(text)
    if not metrics and not re.search(r"主要财务|关键数据|财务表现|财报表现|财务指标|整体表现|(?:分析|解读|总结).{0,8}财报", text):
        return []
    quarter = requested_quarter(text)
    if conflicting_fact_periods(text) or ("单季" in text and quarter is None):
        return []
    report_end = context.get("period_end")
    cumulative_quarters = cumulative_period_quarters(text)
    if not cumulative_quarters and _CUMULATIVE_REQUEST.search(text):
        cumulative_quarters = _query_quarters(text)
    if cumulative_quarters:
        report_end = f"{context['report_year']}-{_COLUMNS[1][next(iter(cumulative_quarters)) - 1]}"
    grouped: dict[tuple, list[ReportFact]] = {}
    for fact in sorted(candidates, key=lambda fact: fact.scope != "consolidated"):
        scope = "issuer_eps" if fact.metric == "deducted_eps" else fact.scope
        key = (fact.ts_code, fact.metric, fact.period_start, fact.period_end, fact.basis, scope, fact.unit)
        grouped.setdefault(key, []).append(fact)
    unambiguous = [rows[0] for rows in grouped.values() if len({row.value for row in rows}) == 1]
    if quarter:
        year = int(context["report_year"])
        starts, ends = _COLUMNS
        start = date.fromisoformat(f"{year}-{starts[quarter - 1]}")
        end = date.fromisoformat(f"{year}-{ends[quarter - 1]}")
        facts = [
            fact for fact in unambiguous if fact.period_end == end
            and (fact.period_start in {start, None} and (quarter == 1 or fact.basis != "cumulative"))
        ]
        cashflow_conflicts = any(
            key[1] == "operating_cashflow" and key[2] == start and key[3] == end
            and len({fact.value for fact in rows}) > 1
            for key, rows in grouped.items()
        )
        if quarter == 2 and not cashflow_conflicts and not any(f.metric == "operating_cashflow" for f in facts):
            operands = {
                f.period_end.month: f for f in unambiguous if f.metric == "operating_cashflow"
                and f.basis == "cumulative" and f.period_start == date(year, 1, 1)
            }
            if 3 in operands and 6 in operands:
                q1, h1 = operands[3], operands[6]
                facts.append(_make_fact(
                    ts_code=h1.ts_code, metric=h1.metric, start=start, end=end, basis="single_quarter",
                    scope=h1.scope, unit="CNY", value=subtract_cumulative_cashflow(h1.value, q1.value),
                    evidence=(*h1.evidence, *q1.evidence), operation="difference",
                ))
    else:
        facts = [f for f in unambiguous if f.period_end.isoformat() == report_end and f.basis != "single_quarter"]
    if "net_margin" in metrics:
        operands = {f.metric: f for f in facts if f.metric in {"revenue", "parent_net_profit"} and f.unit == "CNY"}
        revenue, profit = operands.get("revenue"), operands.get("parent_net_profit")
        if (
            revenue and profit and revenue.value > 0
            and (profit.ts_code, profit.period_start, profit.period_end, profit.basis, profit.scope)
            == (revenue.ts_code, revenue.period_start, revenue.period_end, revenue.basis, revenue.scope)
            and revenue.evidence[0].report_id == profit.evidence[0].report_id
        ):
            ratio = net_margin_percentage(profit.value, revenue.value)
            if abs(ratio) < Decimal("1e18"):
                facts.append(_make_fact(
                    ts_code=profit.ts_code, metric="net_margin", start=profit.period_start, end=profit.period_end,
                    basis=profit.basis, scope=profit.scope, unit="percent",
                    value=ratio.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                    evidence=(*profit.evidence, *revenue.evidence), operation="ratio",
                ))
    matched = [
        fact for fact in facts if (not metrics or fact.metric in metrics)
        and (fact.scope == "consolidated" or "合并" not in compact_scope)
    ][:MAX_FACTS]
    return [fact.model_copy(update={"fact_id": _digest(fact.model_dump(mode="json", exclude={"fact_id"}))}) for fact in matched]


def render_fact(fact: ReportFact) -> str:
    unit = {"CNY": " 元", "CNY_per_share": " 元/股", "percent": "%"}[fact.unit]
    return f"{_LABELS[fact.metric]} {format(fact.value, 'f')}{unit}"


def select_undisclosed_cashflow_cell(
    question: str, cells: list[EvidenceRow], candidates: list[ReportFact],
) -> EvidenceRow | None:
    text = unicodedata.normalize("NFKC", question)
    if (not cells or requested_quarter(text) != 3 or requested_metrics(text) != {"operating_cashflow"}
            or _UNSUPPORTED_METRIC.search(text) or _PARENT_SCOPE_REQUEST.search(re.sub(r"\s+", "", text))
            or "合并" in text):
        return None
    cell = cells[0]
    if any(fact.metric == cell.metric and fact.period_start == cell.period_start and fact.period_end == cell.period_end
           for fact in candidates):
        return None
    return cell


def _source_chunk(source: EvidenceRow, *, undisclosed: bool = False) -> dict[str, Any]:
    return {
        "chunk_id": source.evidence_id, "source_chunk_id": source.chunk_id, "report_id": source.report_id,
        "report_type": source.report_type, "period": source.period_end.isoformat(),
        "page_start": source.page_start, "pdf_url": source.pdf_url, "pdf_sha256": source.pdf_sha256,
        "extraction_version": source.extraction_version, "line_index": source.line_index,
        "row_index": source.row_index, "column_index": source.column_index,
        "section_title": "主要会计数据和财务指标" if undisclosed else "已核验财务字段",
        "content": (f"{_LABELS[source.metric]} {source.raw_value}{source.raw_unit}（报告期末 {source.period_end}）"
                    if not undisclosed else f"{_LABELS[source.metric]}单季栏为「—」。"),
        **({"cell_status": "not_disclosed"} if undisclosed else {}),
    }


def publish_report_answer(
    facts: list[ReportFact], *, draft: dict[str, Any] | None = None, reason: str = "",
    expected_metrics: set[str] | None = None,
    undisclosed_cell: EvidenceRow | None = None,
) -> dict[str, Any]:
    """The only analysis publication path. Cache/draft fields can only select IDs."""
    catalog = {fact.fact_id: fact for fact in facts}
    try:
        selection = ReportDraft.model_validate(draft)
        if not selection.fact_ids or len(set(selection.fact_ids)) != len(selection.fact_ids):
            raise ValueError("empty or duplicate claims")
        published = [catalog[fact_id] for fact_id in selection.fact_ids]
        valid = True
    except (ValidationError, ValueError, KeyError):
        published = facts
        valid = False
    missing = (expected_metrics or set()) - {f.metric for f in published}
    partial = not valid or bool(missing) or bool(reason)
    sources = {}
    lines = []
    for fact in published:
        row = render_fact(fact)
        period = f"{fact.period_start} 至 {fact.period_end}" if fact.period_start else str(fact.period_end)
        basis = {"single_quarter": "单季", "cumulative": "累计", "point_in_time": "期末"}[fact.basis]
        notes = {"difference": "，半年累计减一季度累计", "ratio": "，归母净利润除以营业收入"}.get(fact.operation, "")
        scope = "合并" if fact.scope == "consolidated" else "公司披露"
        lines.append(f"- {row}（{fact.ts_code}，{period}，{scope}{basis}{notes}）")
        for source in fact.evidence:
            sources[source.evidence_id] = _source_chunk(source)
    limitations = []
    if reason:
        limitations.append(reason)
    if undisclosed_cell is not None:
        sources[undisclosed_cell.evidence_id] = _source_chunk(undisclosed_cell, undisclosed=True)
        limitations.append("该报告的主要财务指标表将单季经营活动现金流量净额标为「—」，该栏未披露此口径。")
    elif not published:
        limitations.append("缺少所问指标、期间及单位的可核验财报事实。")
    elif missing:
        limitations.append("部分所问指标缺少同口径证据。")
    if published and not valid:
        limitations.append("自动总结未通过事实校验，以下为可核验的财报事实。")
    answer = "## 结论\n"
    if published:
        answer += "已核验的财报事实如下。"
    elif undisclosed_cell is None:
        answer += "当前资料不足以回答所问财务数据。"
    if limitations:
        answer += "\n\n" + "\n".join(limitations)
    if undisclosed_cell is None:
        answer += "\n\n## 关键数据\n" + ("\n".join(lines) if lines else "暂无可发布的财务数值。")
    return {
        "publication_contract": CONTRACT,
        "status": "partial_success" if (published and partial) or undisclosed_cell else "completed" if published else "failed",
        "answer": answer, "partial": partial or not published,
        "confidence": "high" if published and not partial else "medium" if published else "low",
        "source_chunks": list(sources.values()), "evidence_used": list(sources), "data_limitations": limitations,
        "report_facts": [fact.model_dump(mode="json") for fact in published],
        "claim_ids": [fact.fact_id for fact in published],
        "numeric_validation": {
            "valid": valid and bool(published), "evidence_available": bool(facts),
            "reason": "ok" if valid else "unbound_report_claims" if facts else "numeric_evidence_missing",
            "replaced_count": 0, "unsupported_count": 0 if valid else int(bool(draft)), "has_artifacts": False,
        },
    }
