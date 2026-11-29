"""Recover statement cells from native glyph geometry, retaining original locators.

This is a second reading of the same immutable PDF, not an OCR result or a
financial approval. Text, coordinates and registered statement headers must
agree before a recovered value can enter the machine-verified catalogue.
"""
from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.full_report.financial_cells import _PERIOD_TOKEN, _statement_heading, statement_cells
from app.services.report_fact_publication import ReportFact, _VALUE
from app.services.verified_report_revision import VerifiedReportRevision
from app.services.full_report.source_quality import financial_native

LAYOUT_CELL_VERSION = "native-statement-layout-v3-research-expense"
Cell = dict[str, Any]
Row = dict[str, Any]


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _center(cell: Cell) -> float:
    return (cell["bbox"][0] + cell["bbox"][2]) / 2


def _valid_box(cell: Cell) -> bool:
    box = cell.get("bbox", [])
    return (len(box) == 4 and all(isinstance(x, (float, int)) and math.isfinite(x) and 0 <= x <= 1 for x in box)
            and box[0] < box[2] and box[1] < box[3])


def _partition(centers: list[float], target: float) -> int:
    """Printed peer headers define disjoint column regions at their midpoints."""
    return sum(target > (left + right) / 2 for left, right in zip(centers, centers[1:]))


def _combine_fragments(rows: list[Row]) -> None:
    # A year/range/date or duration can be printed on two physical baselines.
    # Join only explicit period fragments whose horizontal spans overlap.
    for index, row in enumerate(rows):
        for cell in row["cells"]:
            token = _compact(cell["raw_text"])
            if not re.fullmatch(r"20\d{2}年(?:[147]-(?:3|6|9|12))?|自[147]月1日|截至", token):
                continue
            choices = []
            for following in rows[index + 1:index + 3]:
                for suffix in following["cells"]:
                    text = _compact(suffix["raw_text"])
                    if not re.fullmatch(r"月|\d{1,2}月\d{1,2}日|(?:至)?\d{1,2}月\d{1,2}日止[三六九十二0-9]+个月", text):
                        continue
                    overlap = min(cell["bbox"][2], suffix["bbox"][2]) - max(cell["bbox"][0], suffix["bbox"][0])
                    if overlap > 0 and 0 < suffix["bbox"][1] - cell["bbox"][1] < 0.04:
                        choices.append(suffix)
            if len(choices) != 1:
                continue
            suffix = choices[0]
            cell["raw_text"] = token + _compact(suffix["raw_text"])
            cell["source_cells"] += suffix["source_cells"]
            suffix["consumed"] = True
    for row in rows:
        row["cells"] = [cell for cell in row["cells"] if not cell.get("consumed")]


def _duration(text: str) -> tuple[int, int, int] | None:
    token = _compact(text)
    cumulative = re.fullmatch(r"(?:截至)?(\d{1,2})月(\d{1,2})日止(三|六|九|十二|3|6|9|12)个月", token)
    if cumulative:
        count = {"三": 3, "六": 6, "九": 9, "十二": 12, "3": 3, "6": 6, "9": 9, "12": 12}[cumulative[3]]
        if int(cumulative[1]) == count:
            return 1, count, int(cumulative[2])
    quarter = re.fullmatch(r"自([147])月1日至(3|6|9)月(30|31)日止(?:三|3)个月", token)
    if quarter and int(quarter[2]) - int(quarter[1]) == 2:
        return int(quarter[1]), int(quarter[2]), int(quarter[3])
    return None


def _expand_group_periods(rows: list[Row], end: date) -> None:
    for index, row in enumerate(rows):
        years = [c for c in row["cells"] if re.fullmatch(r"20\d{2}年", _compact(c["raw_text"]))]
        if len(years) < 4:
            continue
        groups = [c for previous in rows[max(0, index - 5):index] for c in previous["cells"] if _duration(c["raw_text"])]
        if not groups:
            continue
        # Use one printed header tier, not overlapping titles from earlier rows.
        baseline = max(c["bbox"][1] for c in groups)
        groups = sorted([c for c in groups if abs(c["bbox"][1] - baseline) < 0.006], key=_center)
        if len(groups) * 2 != len(years):
            continue
        # These spanning captions are right-aligned with the final year column
        # of each printed group. Their text midpoint is NOT the group midpoint.
        edges = [c["bbox"][2] for c in groups]
        assignments = [[c for c in years if (edges[group - 1] if group else -1) + 0.001 < _center(c) < edges[group] + 0.001]
                       for group in range(len(groups))]
        if any(len(part) != 2 or {_compact(c["raw_text"])[:4] for c in part} != {str(end.year), str(end.year - 1)} for part in assignments):
            continue
        if any(abs(group["bbox"][2] - part[-1]["bbox"][2]) > 0.012 for group, part in zip(groups, assignments)):
            continue
        for group, part in zip(groups, assignments):
            start_month, last_month, day = _duration(group["raw_text"])
            if (last_month, day) != (end.month, end.day):
                continue
            for cell in part:
                year = int(_compact(cell["raw_text"])[:4])
                cell["raw_text"] = f"{year}年{start_month}-{last_month}月"
                cell["period_group_sources"] = group["source_cells"]


def _reading_rows(page: dict[str, Any], end: date) -> list[Row]:
    rows = []
    for source in page.get("table_rows", []):
        cells = deepcopy(source["cells"])
        if not cells or not all(_valid_box(c) and isinstance(c.get("raw_text"), str) and c.get("cell_id") for c in cells):
            continue
        cells.sort(key=lambda c: c["bbox"][0])
        # Overlapping glyph groups do not provide an unambiguous cell boundary.
        if any(left["bbox"][2] > right["bbox"][0] + 0.0001 for left, right in zip(cells, cells[1:])):
            continue
        for cell in cells:
            cell["source_cells"] = [{"cell_id": cell.get("cell_id"), "row_id": source["row_id"],
                                     "raw_text": cell["raw_text"], "bbox": list(cell["bbox"])}]
        rows.append({"row_id": source["row_id"], "cells": cells})
    _combine_fragments(rows)
    _expand_group_periods(rows, end)
    _mark_absent_parent_columns(rows)
    return rows


def _mark_absent_parent_columns(rows: list[Row]) -> None:
    """Keep blank NONSELECTED parent columns in a mixed-table reading grid.

    An absent slot is not a PDF cell and has no source ID or numeric value.
    It cannot become a fact. All consolidated numeric cells must be present.
    """
    mixed, headers, scopes = False, [], []
    for row in rows:
        title = _statement_heading("".join(c["raw_text"] for c in row["cells"]))
        if title is not None:
            mixed, headers, scopes = title[0] == "mixed", [], []
            continue
        periods = [c for c in row["cells"] if _PERIOD_TOKEN.fullmatch(_compact(c["raw_text"]))]
        if len(periods) >= 4:
            headers = periods
            continue
        scope_cells = [c for c in row["cells"] if _compact(c["raw_text"]) in {"本集团", "合并", "本行", "银行", "母公司", "公司"}]
        if scope_cells:
            scopes = scope_cells
            continue
        if not mixed or not headers or not scopes:
            continue
        scope_centers = [_center(c) for c in scopes]
        roles = [_compact(scopes[_partition(scope_centers, _center(c))]["raw_text"]) for c in headers]
        group = {i for i, role in enumerate(roles) if role in {"本集团", "合并"}}
        if not group or len(group) == len(headers):
            continue
        centers = [_center(c) for c in headers]
        left_edge = centers[0] - (centers[1] - centers[0]) / 2
        numeric = [c for c in row["cells"] if _numeric(c) is not None and _center(c) > left_edge]
        mapped = {_partition(centers, _center(c)): c for c in numeric}
        if len(mapped) != len(numeric) or not group.issubset(mapped):
            continue
        missing = set(range(len(headers))) - set(mapped)
        if not missing or missing.intersection(group):
            continue
        # Respect explicitly printed non-numeric/dash cells; only mark genuinely
        # empty parent slots, never replace a combined or unreadable value.
        occupied = {_partition(centers, _center(c)) for c in row["cells"] if _center(c) > left_edge}
        y = min(c["bbox"][1] for c in numeric)
        for column in missing - occupied:
            row["cells"].append({"raw_text": "—", "is_absent_slot": True, "source_cells": [],
                                 "bbox": [centers[column] - .0001, y, centers[column] + .0001, y + .001]})
        row["cells"].sort(key=_center)


def _line(row: Row) -> str:
    result = ""
    for cell in row["cells"]:
        # Padding comes from original x coordinates; it never splits an amount.
        offset = round(cell["bbox"][0] * 600)
        result += " " * max(2 if result else 0, offset - len(result)) + unicodedata.normalize("NFKC", cell["raw_text"])
    return result


def _numeric(cell: Cell) -> Decimal | None:
    match = _VALUE.fullmatch(_compact(cell["raw_text"]))
    if not match:
        return None
    value = match["value"].replace(",", "").replace("−", "-")
    if value.startswith("("):
        value = "-" + value[1:-1]
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def layout_statement_cells(
    context: dict[str, Any], revision: VerifiedReportRevision, pages: list[dict[str, Any]],
    *, diagnostics: list[dict[str, Any]] | None = None,
) -> tuple[list[ReportFact], list[dict[str, Any]]]:
    """Feed a geometry-based reading through the same strict statement contract."""
    end = date.fromisoformat(context["period_end"])
    page_rows = {p["physical_page"]: _reading_rows(p, end) for p in pages if financial_native(p)}
    readings = tuple((number, "\n".join(_line(row) for row in rows)) for number, rows in page_rows.items())
    if sum(len(text) for _, text in readings) > 20_000_000 or any(len(text) > 1_000_000 for _, text in readings):
        raise ValueError("LAYOUT_READING_RESOURCE_LIMIT")
    native = revision.__class__(revision.report_id, revision.ts_code, revision.sha256, revision.source_url, readings)
    observed: list[dict[str, Any]] = []
    candidates, origins = statement_cells(context, native, diagnostics=observed)
    provenance = {item["evidence_id"]: item for item in origins}
    facts, verified, admitted_ids = [], [], {}
    for fact in candidates:
        evidence = fact.evidence[0]
        proof = provenance[evidence.evidence_id]
        rows = page_rows[evidence.page_start]
        header_index = proof["header"]["line_index"] - 1
        header_rows = page_rows.get(proof["header"]["physical_page"], [])
        if header_index >= len(header_rows):
            continue
        header = header_rows[header_index]
        count = len(proof["header"]["column_path"])
        header_cells = [c for c in header["cells"] if _PERIOD_TOKEN.fullmatch(c["raw_text"].strip())
                        or re.fullmatch(r"(?:本年|上年)(?:年末余额|金额|发生额)(?:\(已重述\))?|期末余额|期初余额|本期发生额|上期发生额", _compact(c["raw_text"]))]
        if len(header_cells) != count:
            continue
        selected = None
        label_row = rows[evidence.line_index - 1]
        labels = [c for c in label_row["cells"] if re.search(r"利润|归属|现金|资产|权益|营业|经营|筹资|投资|母公司股东|研发|研究与开发", c["raw_text"])]
        label_text = _compact("".join(c["raw_text"] for c in label_row["cells"] if _numeric(c) is None and not c.get("is_absent_slot")))
        if not labels or _compact(proof["raw_label"]) not in label_text:
            continue
        for source_row in rows[evidence.line_index - 1:evidence.line_index + 2]:
            values = [c for c in source_row["cells"] if _numeric(c) is not None]
            centers = [_center(c) for c in header_cells]
            left_edge = centers[0] - (centers[1] - centers[0]) / 2 if len(centers) > 1 else 0
            values = [c for c in values if _center(c) > left_edge]
            mapped = {_partition(centers, _center(c)): c for c in values}
            cell = mapped.get(evidence.column_index - 1)
            if cell is None or len(mapped) != len(values) or not cell["source_cells"]:
                continue
            if _numeric(cell) != Decimal(evidence.raw_value):
                continue
            vertical_gap = min(max(0, c["bbox"][1] - cell["bbox"][3], cell["bbox"][1] - c["bbox"][3]) for c in labels)
            if vertical_gap > 0.008:
                continue
            selected = cell
            break
        if selected is None:
            continue
        if proof["column_scope_evidence"]:
            scope_rows = page_rows.get(proof["column_scope_evidence"]["physical_page"], [])
            scope_index = proof["column_scope_evidence"]["line_index"] - 1
            if scope_index >= len(scope_rows):
                continue
            scope_row = scope_rows[scope_index]
            scopes = [c for c in scope_row["cells"] if _compact(c["raw_text"]) in {"本集团", "合并", "本行", "银行", "母公司", "公司"}]
            if not scopes:
                continue
            scope_cell = scopes[_partition([_center(c) for c in scopes], _center(header_cells[evidence.column_index - 1]))]
            if _compact(scope_cell["raw_text"]) not in {"本集团", "合并"}:
                continue
        original_header = header_cells[evidence.column_index - 1]
        supporting_cells = {}
        for kind in ("scope_evidence", "unit_evidence", "column_scope_evidence", "attribution_evidence"):
            source = proof.get(kind)
            source_rows = page_rows.get(source["physical_page"], []) if source else []
            source_index = source["line_index"] - 1 if source else -1
            supporting_cells[kind] = ([cell for c in source_rows[source_index]["cells"] for cell in c["source_cells"]]
                                      if 0 <= source_index < len(source_rows) else [])
        if not supporting_cells["scope_evidence"] or not supporting_cells["unit_evidence"]:
            continue
        locator = {"data_cells": selected["source_cells"], "header_cells": original_header["source_cells"],
                   "period_group_cells": original_header.get("period_group_sources", []), **supporting_cells}
        fingerprint = hashlib.sha256(f"{LAYOUT_CELL_VERSION}:{evidence.evidence_id}:{locator}".encode()).hexdigest()
        admitted_ids[evidence.evidence_id] = fingerprint
        evidence = evidence.model_copy(update={"evidence_id": fingerprint, "extraction_version": LAYOUT_CELL_VERSION})
        facts.append(fact.model_copy(update={"evidence": (evidence,)}))
        verified.append({**proof, "evidence_id": fingerprint, "reading_version": LAYOUT_CELL_VERSION,
                         "native_cell_locator": locator, "line_index_kind": "coordinate_reading",
                         "scope_evidence_ids": [f"{revision.sha256}:{cell['cell_id']}"
                                                for kind in ("scope_evidence", "column_scope_evidence", "attribution_evidence")
                                                for cell in supporting_cells[kind]]})
    if diagnostics is not None:
        for entry in observed:
            rows = page_rows[entry["physical_page"]]
            index = entry["line_index"] - 1
            entry["reading_version"] = LAYOUT_CELL_VERSION
            entry["source_rows"] = [c["source_cells"] for row in rows[index:index + 1] for c in row["cells"]]
            previous_ids = entry["evidence_ids"]
            entry["evidence_ids"] = [admitted_ids[eid] for eid in previous_ids if eid in admitted_ids]
            if previous_ids and not entry["evidence_ids"]:
                entry.update(failure_stage="alignment", reason_code="NATIVE_CELL_MAPPING_UNCONFIRMED")
        diagnostics.extend(observed)
    return facts, verified
