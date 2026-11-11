"""Canonical reporting-period intent shared by routing and report selection."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date

REPORT_ID_REFERENCE = re.compile(
    r"(?<![a-z0-9_])(?:report[_\s]+id|(?:财报|报告)\s*ID)\s*[=:：#]?\s*([0-9]+)(?![a-z0-9_])",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<![0-9.])(20[0-9]{2})(?![0-9.])")
_DATE = re.compile(
    r"(?<!\d)(20\d{2})\s*[-/.年]\s*(\d+)\s*[-/.月]\s*(\d+)(?!\d|\s*月)"
)
EXPLICIT_CUMULATIVE_PERIOD = re.compile(
    r"前\s*(?P<quarters>[一二三四1-4])\s*(?:个\s*)?季(?:度)?"
    r"|前\s*(?P<months>[三六九]|3|6|9|12)\s*个?月"
    r"|(?<!\d)1\s*(?:月\s*)?[-—–至到]\s*(?P<end_month>3|6|9|12)\s*月"
)
_PERIOD_NUMBER = {"一": 1, "二": 2, "三": 3, "四": 4, "六": 6, "九": 9}
_TYPE_BY_QUARTER = {1: "q1", 2: "semi", 3: "q3", 4: "annual"}
_END_BY_TYPE = {"q1": "03-31", "semi": "06-30", "q3": "09-30", "annual": "12-31"}
_TYPE_BY_END = {day: kind for kind, day in _END_BY_TYPE.items()}
_TYPE_ALIASES = {"semi_annual": "semi", "q2": "semi"}
_TYPE_PATTERNS = (
    ("semi", re.compile(r"半年度报告|半年报|中报|上半年|第二季度|(?<![A-Z])(?:Q2|H1)(?![A-Z])", re.I)),
    ("annual", re.compile(r"(?<!半)年度报告|(?<!半)年报|\bannual report\b|\bFY\s*20\d{2}(?!\d)", re.I)),
    ("q1", re.compile(r"一季报|第一季度|(?<![A-Z])Q1(?![A-Z])", re.I)),
    ("q3", re.compile(r"三季报|第三季度|(?<![A-Z])Q3(?![A-Z])", re.I)),
    ("q4", re.compile(r"四季报|第四季度|(?<![A-Z])Q4(?![A-Z])", re.I)),
)


def canonical_report_type(value: str | None) -> str | None:
    normalized = value.strip().lower() if value else None
    return _TYPE_ALIASES.get(normalized, normalized)


def cumulative_period_quarters(text: str) -> set[int]:
    quarters = set()
    for match in EXPLICIT_CUMULATIVE_PERIOD.finditer(text):
        token = match["quarters"] or match["months"] or match["end_month"]
        number = int(token) if token.isascii() else _PERIOD_NUMBER[token]
        quarters.add(number if match["quarters"] else number // 3)
    return quarters


@dataclass(frozen=True)
class ReportPeriod:
    year: int | None = None
    report_type: str | None = None
    period_end: str | None = None
    conflict: bool = False
    allowed_years: frozenset[int] = frozenset()
    report_id: int | None = None

    def matches(
        self, year: int | None, report_type: str | None, period_end: str | None, *, report_id: int | None = None,
    ) -> bool:
        return (
            not self.conflict
            and (self.report_id is None or report_id == self.report_id)
            and (self.year is None or year == self.year)
            and (not self.allowed_years or year in self.allowed_years)
            and (self.report_type is None or canonical_report_type(report_type) == self.report_type)
            and (self.period_end is None or period_end == self.period_end)
        )


def parse_report_period(
    question: str, *, years: list[int] | None = None, report_types: list[str] | None = None,
    report_id: int | None = None,
) -> ReportPeriod:
    normalized = unicodedata.normalize("NFKC", question or "")
    try:
        report_ids = {int(match[1]) for match in REPORT_ID_REFERENCE.finditer(normalized)}
    except ValueError:
        return ReportPeriod(conflict=True)
    if report_id is not None:
        report_ids.add(report_id)
    if len(report_ids) > 1 or any(not 1 <= value <= 2_147_483_647 for value in report_ids):
        return ReportPeriod(conflict=True)
    explicit_id = next(iter(report_ids), None)
    text = REPORT_ID_REFERENCE.sub(" ", normalized)

    try:
        dates = {date(*(int(group) for group in match.groups())) for match in _DATE.finditer(text)}
    except (ValueError, OverflowError):
        return ReportPeriod(conflict=True)
    if len(dates) > 1:
        return ReportPeriod(conflict=True)
    end = next(iter(dates), None)

    cumulative_types = {_TYPE_BY_QUARTER[quarter] for quarter in cumulative_period_quarters(text)}
    remaining_text = EXPLICIT_CUMULATIVE_PERIOD.sub(" ", text)
    text_types = {kind for kind, pattern in _TYPE_PATTERNS if pattern.search(remaining_text)} | cumulative_types
    # An annual report's quarterly table can answer a single-quarter metric.
    # Here the quarter constrains the metric period, while 年报 identifies the document.
    if "annual" in text_types and re.search(r"单季|分季度", text) and not re.search(r"半年报|半年度报告|中报|上半年", text):
        text_types.difference_update({"q1", "semi", "q3", "q4"})
    requested_type = canonical_report_type(report_types[0]) if report_types else None
    if requested_type:
        text_types.add(requested_type)
    if len(text_types) > 1:
        return ReportPeriod(conflict=True)

    report_type = next(iter(text_types), None)
    text_years = {int(match[1]) for match in _YEAR.finditer(_DATE.sub(" ", text))}
    if end:
        text_years.add(end.year)
    allowed_years = set(years or ())
    candidates = text_years & allowed_years if text_years and allowed_years else text_years or allowed_years
    if (text_years and allowed_years and not candidates) or len(text_years) > 1:
        return ReportPeriod(conflict=True)
    if len(candidates) > 1:
        if explicit_id is not None:
            return ReportPeriod(report_type=report_type, allowed_years=frozenset(candidates), report_id=explicit_id)
        return ReportPeriod(conflict=True)
    year = next(iter(candidates), None)

    if end:
        date_type = _TYPE_BY_END.get(end.strftime("%m-%d"))
        if report_type and report_type != date_type:
            return ReportPeriod(conflict=True)
        return ReportPeriod(end.year, date_type, end.isoformat(), report_id=explicit_id)

    day = _END_BY_TYPE.get(report_type)
    return ReportPeriod(year, report_type, f"{year}-{day}" if year and day else None, report_id=explicit_id)
