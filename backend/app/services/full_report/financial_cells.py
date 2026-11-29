"""Full-document statement cells with explicit comparative columns and currency evidence."""
from __future__ import annotations

import re
import hashlib
from datetime import date

from app.services.report_fact_publication import (
    ReportFact, _VALUE, _column_period, _heading_scope, _row_fact, _source_rows,
)
from app.services.verified_report_revision import VerifiedReportRevision

FINANCIAL_CELL_VERSION = "full-statement-cells-v8-research-expense"
_LABELS = {
    "营业总收入": "total_revenue", "营业收入": "revenue", "营业收入合计": "revenue", "营业成本": "operating_cost",
    "研发费用": "research_expense", "研究与开发费用": "research_expense",
    "净利润": "net_profit", "归属于母公司股东的净利润": "parent_net_profit",
    "归属于上市公司股东的净利润": "parent_net_profit", "归属于本行股东的净利润": "parent_net_profit",
    "营业利润": "operating_profit", "利润总额": "total_profit", "资产总计": "total_assets",
    "归属于母公司股东权益合计": "parent_equity",
    "归属于母公司所有者权益合计": "parent_equity",
    "归属于母公司所有者的净利润": "parent_net_profit",
    "归属于本行股东的净利润": "parent_net_profit",
    "归属于本行股东权益": "parent_equity",
    "归属于本行股东权益合计": "parent_equity",
    "本行股东的净利润": "parent_net_profit",
    "资产总额": "total_assets",
    "资产合计": "total_assets",
    "归属于母公司所有者权益(或股东权益)合计": "parent_equity",
    "归属于母公司股东的权益": "parent_equity",
    "经营活动(使用)/产生的现金流量净额": "operating_cashflow",
    "经营活动产生/(使用)的现金流量净额": "operating_cashflow",
    "经营活动使用的现金流量净额": "operating_cashflow",
    "经营活动产生的现金流量净额": "operating_cashflow",
    "投资活动产生的现金流量净额": "investing_cashflow",
    "筹资活动产生的现金流量净额": "financing_cashflow",
}
_CURRENCY_DECLARATION = re.compile(r"本(?:公司|集团)编制本财务报表(?:时)?所采用的货币为([^。；;\n]{1,12})")
_REPORTING_CURRENCY = re.compile(
    r"本(?:合并)?财务报表(?:的列报货币为人民币(?:元)?(?=[。；;]|$)"
    r"|以人民币(?:亿元|百万元|万元|千元|元)?(?:列报|列示))"
)

_LOSS_DISPLAY_PREFIXES = frozenset(
    full[:length]
    for phrase in ("净亏损", "亏损", "净损失", "损失")
    for opening, closing in (("“", "”"), ('"', '"'), ("", ""))
    for minus in "-—–－−"
    for full in (f"{phrase}以{opening}{minus}{closing}号填列)",)
    for length in range(len(phrase) + 1, len(full) + 1)
)


def reporting_currency_evidence(revision: VerifiedReportRevision) -> list[dict]:
    declarations = []
    for page, text in revision.pages:
        compact = re.sub(r"\s+", "", text)
        for match in _CURRENCY_DECLARATION.finditer(compact):
            if match[1] != "人民币":
                return []
            declarations.append({"physical_page": page, "excerpt": match[0]})
        for match in _REPORTING_CURRENCY.finditer(compact):
            declarations.append({"physical_page": page, "excerpt": match[0]})
    return declarations



# Only full, explicit statement headings can establish consolidated scope. Mixed
# group/company statements additionally require per-column scope evidence.
_STATEMENT = r"资产负债表|利润表|现金流量表"
_PERIOD_TOKEN = re.compile(
    r"20\d{2}\s*年(?:\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|\s*(?:[147]|10)\s*(?:月\s*)?[-—–至－]\s*(?:3|6|9|12)\s*月"
    r"|\s*前[三3]\s*季度|\s*第?[一二三四1234]\s*季度|\s*半年度?|\s*度)?"
)
_SCOPE_TOKEN = re.compile(r"本集团|合并|本行|银行|母公司|公司")
_CELL = re.compile(rf"{_VALUE.pattern}|(?P<missing>——|—|–|--|-)")


def _statement_heading(row: str) -> tuple[str, str] | None:
    compact = re.sub(r"\s+", "", row)
    compact = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.]|\([一二三四五六七八九十\d]+\))", "", compact)
    compact = re.sub(r"^(?:未经审计|经审计)", "", compact)
    compact = re.sub(r"^20\d{2}年(?:半年度|度)", "", compact)
    compact = re.sub(r"^20\d{2}年1[-—–至－](?:3|6|9|12)月", "", compact)
    compact = re.sub(r"[-—–]按中国会计准则编制", "", compact)
    # Some bank pages repeat a short table title before their full title.
    compact = re.sub(rf"^({_STATEMENT})(?=合并及)", "", compact)
    mixed = re.fullmatch(rf"合并及(?:银行|本行|公司|母公司)({_STATEMENT})(?:\(续\))?", compact)
    if mixed:
        return "mixed", "balance_sheet" if mixed[1] == "资产负债表" else "flow"
    scope = _heading_scope(compact)
    if scope == "consolidated" and not re.search(_STATEMENT, compact):
        return "unknown", "unknown"
    if scope is not None:
        return scope, "balance_sheet" if "资产负债表" in compact else "flow"
    return None


def _clean_label(label: str) -> str:
    label = re.sub(r"\s+", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十]+、|\d+[.、]|\([一二三四五六七八九十0-9]+\))", "", label)
    label = re.sub(r"\(\d+\)$", "", label).removeprefix("其中:")
    label = re.sub(r"\(附注[一二三四五六七八九十]+、\d+\)$", "", label)
    head, separator, note = label.partition("(")
    # Only a registered complete metric may lose a full/line-truncated LOSS
    # DISPLAY note. Economic qualifiers (deductions, discontinued operations,
    # common shareholders, etc.) are never stripped by this grammar.
    if separator and head in _LABELS and note in _LOSS_DISPLAY_PREFIXES:
        return head
    return label


def _statement_rows(text: str) -> list[tuple[int, str]]:
    rows = _source_rows(text)
    result = []
    index = 0
    while index < len(rows):
        line, raw = rows[index]
        # Rejoin a label printed above/below its amounts only when the complete
        # result is an exact registered label. Row/note numbers are not amounts.
        if index + 1 < len(rows):
            values = _trailing_amounts(raw)
            next_raw = rows[index + 1][1].strip()
            if (len(values) >= 2 and raw[:values[0].start()].strip() and not re.search(r"\d", next_raw)
                    and _clean_label(raw[:values[0].start()] + next_raw) in _LABELS):
                prefix = raw[:values[0].start()].rstrip() + next_raw
                result.append((line, prefix + "  " + raw[values[0].start():]))
                index += 2
                continue
        # Join only a recognisable financial label wrapped onto the next line.
        # Headings, independent labels and arbitrary prose are never merged.
        if not _trailing_amounts(raw) and index + 1 < len(rows):
            next_raw = rows[index + 1][1]
            values = _trailing_amounts(next_raw)
            if len(values) >= 2 and _clean_label(raw.strip() + next_raw[:values[0].start()].strip()) in _LABELS:
                result.append((line, raw.rstrip() + next_raw.lstrip()))
                index += 2
                continue
        result.append((line, raw))
        index += 1
    return result


def _trailing_amounts(row: str) -> list:
    """Return only contiguous terminal numeric cells, excluding label numbers."""
    values = list(_VALUE.finditer(row))
    if not values or row[values[-1].end():].strip():
        return []
    start = len(values) - 1
    while start and not row[values[start - 1].end():values[start].start()].strip():
        start -= 1
    return values[start:]


def _period(text: str, year: int, end: date, kind: str, flow_month: int | None) -> tuple[date, date] | None:
    compact = re.sub(r"\s+", "", text)
    full_date = re.fullmatch(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", compact)
    if full_date:
        try:
            value = date(*map(int, full_date.groups()))
        except ValueError:
            return None
        return (date(value.year, 1, 1), value) if kind == "balance_sheet" else None
    token_year = re.match(r"20\d{2}", compact)
    if not token_year:
        return None
    column_year = int(token_year[0])
    if kind == "balance_sheet":
        return None
    if re.fullmatch(r"20\d{2}年前[三3]季度", compact):
        return date(column_year, 1, 1), date(column_year, 9, 30)
    if re.fullmatch(r"20\d{2}年度?", compact):
        if compact.endswith("年度"):
            return date(column_year, 1, 1), date(column_year, 12, 31)
        if flow_month:
            return date(column_year, 1, 1), date(column_year, flow_month, {3: 31, 6: 30, 9: 30, 12: 31}[flow_month])
        return None
    return _column_period(compact, column_year, date(column_year, end.month, end.day))


def _scope_columns(markers: list[tuple[float, str]], centers: list[float]) -> list[bool]:
    if not markers or not any(scope == "consolidated" for _, scope in markers) or not any(scope == "parent" for _, scope in markers):
        return [False] * len(centers)
    return [min(markers, key=lambda item: abs(item[0] - center))[1] == "consolidated" for center in centers]


def _candidate_metric(row: str) -> str | None:
    amounts = _trailing_amounts(row)
    prefix = row[:amounts[0].start()] if amounts else row
    label = _clean_label(re.split(r"\s{2,}", prefix.strip())[0])
    if label in _LABELS:
        return _LABELS[label]
    # Loose recognition is diagnostics-only; it never admits a financial fact.
    for pattern, metric in (
        (r"^归属于(?:母公司|上市公司|本行).*(?:净利|净亏)", "parent_net_profit"),
        (r"^归属于(?:母公司|上市公司|本行).*(?:权益|净资产)", "parent_equity"),
        (r"^经营活动.*现金流量净", "operating_cashflow"),
        (r"^净利润(?:\(|$)", "net_profit"),
        (r"^营业总收入", "total_revenue"),
        (r"^营业收入", "revenue"),
    ):
        if re.search(pattern, label):
            return metric
    return None


def statement_cells(
    context: dict, revision: VerifiedReportRevision, *, diagnostics: list[dict] | None = None,
) -> tuple[list[ReportFact], list[dict]]:
    year = context["report_year"]
    end = date.fromisoformat(context["period_end"])
    currency_sources = reporting_currency_evidence(revision)
    scope, unit, columns, table_kind = "unknown", None, [], "unknown"
    local_currency = False
    unit_source = scope_source = header = None
    centers, markers = [], []
    scope_header = None
    flow_month = None
    ambiguous_duration = False
    period_markers, period_source = [], None
    attribution_source = None
    attribution_steps = 0
    facts, provenance = [], []
    previous_page = 0
    for page, text in revision.pages:
        if page != previous_page + 1:
            scope, unit, columns = "unknown", None, []
            scope_source = unit_source = header = None
            markers, centers, scope_header, flow_month = [], [], None, None
            period_markers, period_source = [], None
            attribution_source = None
        previous_page = page
        for row_index, (line_index, raw) in enumerate(_statement_rows(text), 1):
            row = raw.strip()
            candidate_metric = _candidate_metric(row)

            def record(stage: str, reason: str, evidence_ids: list[str] | None = None) -> None:
                if diagnostics is not None and candidate_metric:
                    diagnostics.append({
                        "metric": candidate_metric, "physical_page": page, "line_index": line_index,
                        "row_index": row_index, "excerpt": raw[:1500], "failure_stage": stage,
                        "reason_code": reason, "evidence_ids": evidence_ids or [],
                        "scope_evidence": scope_source, "unit_evidence": unit_source,
                        "header": dict(header) if header else None,
                    })

            if (heading := _statement_heading(row)) is not None:
                scope, table_kind = heading
                unit, columns, local_currency, flow_month = None, [], False, None
                unit_source = header = scope_header = None
                markers, centers = [], []
                ambiguous_duration = False
                period_markers, period_source = [], None
                attribution_source = None
                declared = _column_period(re.sub(r"\s+", "", row), year, end)
                if table_kind == "flow" and declared:
                    flow_month = declared[1].month
                scope_source = {"physical_page": page, "line_index": line_index, "excerpt": row}
                continue
            if scope not in {"consolidated", "mixed"}:
                record("scope", "SCOPE_UNCONFIRMED" if scope == "unknown" else "PARENT_STATEMENT_EXCLUDED")
                continue
            compact = re.sub(r"\s+", "", row)
            if attribution_source:
                attribution_steps -= 1
                if page != attribution_source["physical_page"] or attribution_steps < 0:
                    attribution_source = None
            if re.fullmatch(r"净利润归属于:?", compact):
                attribution_source = ({"physical_page": page, "line_index": line_index, "excerpt": row}
                                      if scope_source and "利润表" in scope_source["excerpt"] else None)
                attribution_steps = 2
                continue
            if "归属于" in compact and ("综合收益" in compact or "其他综合" in compact):
                attribution_source = None
            if re.search(r"自[147]月1日至|止三个月", compact):
                ambiguous_duration = True
            # A non-CNY declaration invalidates inheritance, including global notes.
            if re.search(r"美元|港元|港币|欧元|USD|HKD|EUR", compact, re.I):
                if "单位" in compact or "币种" in compact:
                    unit, columns, local_currency = None, [], False
                continue
            unit_match = re.search(r"(?:单位(?::|均为|为|均以)?(?:人民币)?|以人民币)(亿元|百万元|万元|千元|元)(?!/股)", compact)
            if unit_match:
                unit = unit_match[1]
                local_currency = "人民币" in compact
                unit_source = {"physical_page": page, "line_index": line_index, "excerpt": row}
                continue
            if "币种:人民币" in compact:
                local_currency = True
                continue
            ranges = list(re.finditer(r"(?:[147]|10)\s*[-—–至－]\s*(?:3|6|9|12)\s*月", raw))
            remainder = re.sub(r"(?:[147]|10)\s*[-—–至－]\s*(?:3|6|9|12)\s*月|项目|附注|期间|\s+", "", raw)
            if table_kind == "flow" and ranges and not remainder:
                period_markers = [((match.start() + match.end()) / 2, re.sub(r"\s+", "", match[0])) for match in ranges]
                period_source = {"physical_page": page, "line_index": line_index, "excerpt": row}
                if header and centers:
                    columns = [_period(re.match(r"20\d{2}", re.sub(r"\s+", "", label))[0] + "年" +
                                       min(period_markers, key=lambda mark: abs(mark[0] - center))[1],
                                       year, end, table_kind, flow_month)
                               for label, center in zip(header["column_path"], centers)]
                    header["period_evidence"] = period_source
                continue
            # Preserve a declared duration for headers split into a year row and
            # a period row, rather than inferring six/nine months from report type.
            duration = re.search(r"(?:截至.*?止|截至)?([三六九]|十二|3|6|9|12)个月(?:期间)?", compact)
            if duration:
                flow_month = {"三": 3, "六": 6, "九": 9, "十二": 12, "3": 3, "6": 6, "9": 9, "12": 12}[duration[1]]
            standalone = _column_period(compact, year, end)
            if table_kind == "flow" and re.fullmatch(rf"{year}(?:年度|年12月31日止年度)", compact):
                flow_month = 12
            if standalone and table_kind == "flow" and not columns:
                flow_month = standalone[1].month
            scope_row = re.sub(r"^(?:项目|附注|\s)+", "", row)
            if re.fullmatch(r"(?:本集团|合并|本行|银行|母公司|公司|\s)+", scope_row):
                found = list(_SCOPE_TOKEN.finditer(raw))
                markers = [((match.start() + match.end()) / 2, "consolidated" if match[0] in {"本集团", "合并"} else "parent") for match in found]
                scope_header = {"physical_page": page, "line_index": line_index, "excerpt": row}
                continue
            tokens = list(_PERIOD_TOKEN.finditer(raw))
            prefix = re.sub(r"\s+", "", raw[:tokens[0].start()]) if tokens else ""
            if len(tokens) >= 2 and re.fullmatch(r"(?:(?:项目|资产|负债和股东权益)?(?:附注[一二三四五六七八九十\d]*)?|行次)", prefix):
                # Restated/multi-tier adjustment headings need explicit mapping;
                # neither an 'adjusted' nor an 'unadjusted' column is guessed.
                suffix = raw[tokens[-1].end():].strip()
                if suffix:
                    columns, header = [], None
                    continue
                columns = [_period(token[0], year, end, table_kind, flow_month) for token in tokens]
                if period_markers and table_kind == "flow":
                    columns = [_period(token[0][:4] + "年" + min(period_markers, key=lambda mark: abs(mark[0] - (token.start() + token.end()) / 2))[1],
                                       year, end, table_kind, flow_month) for token in tokens]
                if ambiguous_duration and any(re.fullmatch(r"20\d{2}年", re.sub(r"\s+", "", token[0])) for token in tokens):
                    columns = [None] * len(tokens)
                centers = [(match.start() + match.end()) / 2 for match in tokens]
                header = {"physical_page": page, "line_index": line_index, "column_path": [match[0] for match in tokens], "continuation_rows": []}
                if period_source:
                    header["period_evidence"] = period_source
                continue
            relative = re.split(r"\s{2,}", row)
            # Two explicitly named comparable columns can carry a restatement
            # label. This differs from ambiguous before/after subcolumns.
            relative_values = relative[1:]
            if relative_values and re.fullmatch(r"附注", relative_values[0]):
                relative_values = relative_values[1:]
            if (relative[0].replace(" ", "") == "项目" and len(relative_values) == 2
                    and all(re.fullmatch(r"(?:本年|上年)年末余额(?:\(已重述\))?", value) for value in relative_values)
                    and table_kind == "balance_sheet" and end.month == 12):
                columns = [(date(year, 1, 1), end), (date(year - 1, 1, 1), date(year - 1, 12, 31))]
                header = {"physical_page": page, "line_index": line_index, "column_path": relative_values,
                          "continuation_rows": [], "restatement": "已重述" in row}
                continue
            if (relative[0].replace(" ", "") == "项目" and len(relative_values) == 2
                    and relative_values[0] in {"本年金额", "本年发生额"}
                    and re.fullmatch(r"上年(?:金额|发生额)(?:\(已重述\))?", relative_values[1])
                    and table_kind == "flow" and end.month == 12):
                columns = [(date(y, 1, 1), date(y, 12, 31)) for y in (year, year - 1)]
                header = {"physical_page": page, "line_index": line_index, "column_path": relative_values,
                          "continuation_rows": [], "restatement": "已重述" in row}
                continue
            if (relative[0].replace(" ", "") == "项目" and len(relative) == 3
                    and relative[1:] in (["期末余额", "期初余额"], ["本期发生额", "上期发生额"])):
                if table_kind == "balance_sheet" and relative[1] == "期末余额":
                    columns = [(date(year, 1, 1), end), (date(year - 1, 1, 1), date(year - 1, 12, 31))]
                elif table_kind == "flow" and relative[1] == "本期发生额" and (flow_month or end.month in {3, 12}):
                    month = flow_month or end.month
                    columns = [(date(y, 1, 1), date(y, month, {3: 31, 6: 30, 9: 30, 12: 31}[month])) for y in (year, year - 1)]
                else:
                    columns = []
                header = {"physical_page": page, "line_index": line_index, "column_path": relative[1:], "continuation_rows": []}
                continue
            if "调整前" in compact or "调整后" in compact:
                columns = []
                continue
            if header and ("经重列" in compact or "已重述" in compact):
                header.setdefault("restatement_rows", []).append({"physical_page": page, "line_index": line_index, "excerpt": row})
                continue
            if header and columns and all(bounds is None for bounds in columns):
                # Date fragments on the next row belong to their explicit years.
                suffixes = list(re.finditer(r"\d{1,2}\s*月\s*\d{1,2}\s*日", raw))
                residue = re.sub(r"\d{1,2}\s*月\s*\d{1,2}\s*日|\s+", "", raw)
                if (len(suffixes) == len(columns)
                        and re.fullmatch(r"(?:(?:项目|资产|负债和股东权益)?(?:附注[一二三四五六七八九十\d]*)?)", residue)):
                    columns = [_period(label + suffix[0], year, end, table_kind, flow_month) for label, suffix in zip(header["column_path"], suffixes)]
                    header["continuation_rows"].append({"physical_page": page, "line_index": line_index, "excerpt": row})
                    continue
            if not columns or not unit or header is None:
                record("unit" if not unit else "header", "UNIT_UNCONFIRMED" if not unit else "PERIOD_HEADER_UNCONFIRMED")
                continue
            amounts = list(_CELL.finditer(row))
            if len(amounts) < len(columns):
                record("alignment", "VALUE_COLUMN_COUNT_MISMATCH")
                continue
            amounts = amounts[-len(columns):]
            if (row[amounts[-1].end():].strip() or any(
                row[left.end():right.start()].strip() for left, right in zip(amounts, amounts[1:])
            )):
                record("alignment", "VALUE_COLUMN_ALIGNMENT_UNCONFIRMED")
                continue
            label_prefix = row[:amounts[0].start()].rstrip()
            # Layout extraction can put a wide gap inside a loss disclaimer.
            # Accept the complete exact label before interpreting a note column.
            prefix_cells = ([label_prefix] if _clean_label(label_prefix) in _LABELS
                            else re.split(r"\s{2,}", label_prefix))
            cells = prefix_cells + [match[0] for match in amounts]
            # A note column may be present or empty. Read exactly the declared
            # value columns from the right, and keep a separate exact row label.
            if len(cells) not in {len(columns) + 1, len(columns) + 2}:
                record("alignment", "LABEL_NOTE_COLUMN_AMBIGUOUS")
                continue
            label = _clean_label(cells[0])
            metric = ("parent_net_profit" if attribution_source and label == "母公司股东" else _LABELS.get(label))
            if not metric:
                record("label", "LABEL_NOT_REGISTERED_OR_WRAP_UNRESOLVED")
                continue
            if len(cells) == len(columns) + 2 and not re.fullmatch(
                r"(?:[一二三四五六七八九十\d、.()\-]+(?:\([a-z]\))?"
                r"|[一二三四五六七八九十]+\(\d+\)(?:,[一二三四五六七八九十]+\(\d+\))+)", cells[1],
            ):
                record("alignment", "NOTE_COLUMN_UNCONFIRMED")
                continue
            if not (currency_sources or local_currency):
                record("currency", "CURRENCY_UNCONFIRMED")
                continue
            allowed = _scope_columns(markers, centers) if scope == "mixed" else [True] * len(columns)
            # Repeated year-only headers cannot distinguish quarter/cumulative
            # columns. Never manufacture duplicate facts under one period.
            repeated = {bounds for bounds in columns if bounds is not None and sum(
                bounds == other and permitted for other, permitted in zip(columns, allowed)
            ) > 1}
            row_evidence_ids = []
            for column, (cell, bounds) in enumerate(zip(cells[-len(columns):], columns), 1):
                if not allowed[column - 1] or bounds is None or bounds in repeated or bounds[1] > end or not year - 2 <= bounds[1].year <= year:
                    continue
                fact = _row_fact(
                    metric=metric, cell=cell, inherited_unit=unit, currency_is_cny=bool(currency_sources) or local_currency,
                    start=bounds[0], end=bounds[1], ts_code=revision.ts_code, report_id=revision.report_id,
                    report_type=context["report_type"], row_index=row_index, line_index=line_index,
                    scope="consolidated", column_index=column, page=page, url=revision.source_url, pdf_sha256=revision.sha256,
                )
                if fact:
                    evidence = fact.evidence[0]
                    evidence = evidence.model_copy(update={
                        "evidence_id": hashlib.sha256(f"{FINANCIAL_CELL_VERSION}:{evidence.evidence_id}:{metric}:{bounds}".encode()).hexdigest(),
                        "extraction_version": FINANCIAL_CELL_VERSION,
                    })
                    fact = fact.model_copy(update={"evidence": (evidence,)})
                    facts.append(fact)
                    row_evidence_ids.append(fact.evidence[0].evidence_id)
                    provenance.append({"evidence_id": fact.evidence[0].evidence_id, "raw_label": label,
                                       "raw_row": raw, "disclosure_location": "primary_statement",
                                       "consolidation_scope": "consolidated",
                                       "economic_attribution": "parent" if metric in {"parent_net_profit", "parent_equity"} else "group_all",
                                       "attribution_evidence": attribution_source if label == "母公司股东" else None,
                                       "selected_column_index": column,
                                       "selected_period": [str(bounds[0]), str(bounds[1])],
                                       "header": dict(header), "unit_evidence": unit_source, "scope_evidence": scope_source,
                                       "column_scope_evidence": scope_header if scope == "mixed" else None,
                                       "currency_evidence": currency_sources or ([unit_source] if local_currency else []), "raw_unit": unit})
            if row_evidence_ids:
                record("verification", "VERIFIED_CELLS_REQUIRE_CURRENT_PERIOD_CHECK", row_evidence_ids)
            elif not any(allowed):
                record("scope", "COLUMN_SCOPE_UNCONFIRMED")
            elif repeated or any(bounds is None for bounds in columns):
                record("period", "PERIOD_COLUMN_AMBIGUOUS")
            else:
                record("verification", "VALUE_OR_PERIOD_REJECTED")
    return facts, provenance
