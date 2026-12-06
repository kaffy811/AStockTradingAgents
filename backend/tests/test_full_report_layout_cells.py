"""Native-coordinate recoveries require period, group and original-cell proof."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams
from pypdf import PdfReader

from app.services.full_report.financial_cells import statement_cells
from app.services.full_report.layout_cells import layout_statement_cells
from app.services.full_report.parser import _layout_page
from app.services.full_report.preparation import _financial_inventory
from app.services.full_report.review_inventory import currency_review_inventory
from app.services.verified_report_revision import VerifiedReportRevision


def _revision(text="", pages=None):
    return VerifiedReportRevision(1, "000001.SZ", "a" * 64,
                                  "https://static.cninfo.com.cn/report.pdf", pages or ((1, text),))


def _page(rows):
    return {"physical_page": 1, "quality_status": "native_text", "table_rows": [
        {"row_id": f"p1-r{i}", "cells": [
            {"cell_id": f"p1-r{i}-c{j}", "column_index": j, "raw_text": text,
             "bbox": [x, i * .04, x + width, i * .04 + .015]}
            for j, (text, x, width) in enumerate(row, 1)]}
        for i, row in enumerate(rows, 1)]}


def _base_rows():
    return [[("合并利润表", .1, .2)], [("单位：人民币百万元", .6, .25)],
            [("项目", .1, .1), ("2025年1-3月", .5, .12), ("2024年1-3月", .75, .12)],
            [("净利润", .1, .12), ("120", .55, .05), ("90", .8, .04)]]


def test_native_value_requires_original_nonoverlapping_cells():
    ctx = {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}
    facts, proof = layout_statement_cells(ctx, _revision(), [_page(_base_rows())])
    assert {str(f.value) for f in facts} == {"120000000", "90000000"}
    assert all(p["native_cell_locator"]["data_cells"][0]["cell_id"] for p in proof)
    assert all(p["native_cell_locator"]["scope_evidence"] and p["native_cell_locator"]["unit_evidence"] for p in proof)
    rows = _base_rows()
    rows[-1] = [("净利润", .1, .12), ("12090", .5, .35)]
    assert not layout_statement_cells(ctx, _revision(), [_page(rows)])[0]


@pytest.mark.parametrize("damage", ["scope", "currency", "overlap", "header_offset", "bad_box", "no_locator", "ocr"])
def test_ambiguous_or_untrusted_geometry_does_not_admit_values(damage):
    page = _page(_base_rows())
    if damage == "scope":
        page["table_rows"][0]["cells"][0]["raw_text"] = "母公司利润表"
    elif damage == "currency":
        page["table_rows"][1]["cells"][0]["raw_text"] = "单位：百万元"
    elif damage == "overlap":
        page["table_rows"][-1]["cells"][-1]["bbox"][0] = .59
    elif damage == "header_offset":
        page["table_rows"][2]["cells"][1]["bbox"][:1] = [.23]
        page["table_rows"][2]["cells"][1]["bbox"][2] = .3
    elif damage == "bad_box":
        page["table_rows"][-1]["cells"][-1]["bbox"][0] = float("nan")
    elif damage == "no_locator":
        for cell in page["table_rows"][-1]["cells"]:
            cell.pop("cell_id")
    else:
        page["quality_status"] = "ocr_required"
    ctx = {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}
    assert not layout_statement_cells(ctx, _revision(), [page])[0]


def test_failed_coordinate_verification_is_not_reported_as_verified():
    rows = _base_rows()
    rows[2][1] = ("2025年1-3月", .23, .07)
    observations = []
    ctx = {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}
    assert not layout_statement_cells(ctx, _revision(), [_page(rows)], diagnostics=observations)[0]
    assert any(row["reason_code"] == "NATIVE_CELL_MAPPING_UNCONFIRMED" for row in observations)
    assert not any(row["evidence_ids"] for row in observations)


def test_cumulative_caption_is_distinct_from_third_quarter():
    ctx = {"report_year": 2025, "period_end": "2025-09-30", "report_type": "q3"}
    text = "合并利润表\n单位：人民币百万元\n项目  2025年前三季度  2025年第三季度\n净利润  120  30"
    facts, _ = statement_cells(ctx, _revision(text))
    assert {(str(f.period_start), str(f.value)) for f in facts} == {("2025-01-01", "120000000"), ("2025-07-01", "30000000")}


def test_functional_currency_and_domestic_market_never_grant_approval():
    text = "本公司以人民币为记账本位币。\n合并利润表\n单位：千元\n项目  2025年1-3月  2024年1-3月\n净利润  120  90"
    review = currency_review_inventory(_revision(text))
    assert review["financial_review_status"] == "pending" and review["review_record_id"] is None
    assert review["explicit_reporting_declarations"] == []
    assert any(row["classification"] == "functional_currency_not_reporting_approval" for row in review["candidate_declarations"])
    assert not statement_cells({"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}, _revision(text))[0]


@pytest.mark.parametrize("sample_id,numbers,end,metric,value", [
    ("600519.SH-2025-semi_annual", [27, 28, 29], "2025-06-30", "net_profit", "46986681449.24"),
    ("600519.SH-2025-semi_annual", [27, 28, 29], "2025-06-30", "parent_net_profit", "45402962298.10"),
    ("000333.SZ-2025-q1", [8], "2025-03-31", "parent_net_profit", "12422233000"),
    ("000333.SZ-2025-semi_annual", [96, 97], "2025-06-30", "operating_cashflow", "37281015000"),
    ("000333.SZ-2024-annual", [160], "2024-12-31", "operating_cashflow", "60511572000"),
    ("002415.SZ-2024-annual", [161, 162, 163], "2024-12-31", "revenue", "92495525118.30"),
    ("601939.SH-2025-q3", [15, 16], "2025-09-30", "parent_net_profit", "257360000000"),
])
def test_pinned_official_cells_have_native_locators(sample_id, numbers, end, metric, value):
    directory = os.environ.get("FULL_REPORT_GOLDEN_DIR")
    if not directory:
        pytest.skip("requires fixed official PDF corpus")
    source = next(row for row in json.loads((Path(__file__).parent / "fixtures/full_report_sample_plan.json").read_text())["samples"] if row["sample_id"] == sample_id)
    path = Path(directory) / f"{sample_id}.pdf"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == source["sha256"]
    reader = PdfReader(path)
    pages = []
    for number, layout in zip(numbers, extract_pages(path, page_numbers=[n - 1 for n in numbers], laparams=LAParams(all_texts=True))):
        blocks, images, rows = _layout_page(layout, number, include_all_rows=True)
        pages.append({"physical_page": number, "quality_status": "native_text", "blocks": blocks,
                      "table_rows": rows, "text": reader.pages[number - 1].extract_text(extraction_mode="layout")})
    context = {"report_year": source["report_year"], "period_end": end, "report_type": source["report_type"]}
    revision = VerifiedReportRevision(1, source["ts_code"], source["sha256"], source["source_url"], tuple((p["physical_page"], p["text"]) for p in pages))
    facts, proof = layout_statement_cells(context, revision, pages)
    matched = [f for f in facts if f.metric == metric and str(f.value) == value and str(f.period_end) == end]
    assert matched
    ids = {f.evidence[0].evidence_id for f in matched}
    assert all(p["native_cell_locator"]["data_cells"] for p in proof if p["evidence_id"] in ids)
    if sample_id == "601939.SH-2025-q3":
        assert {(str(f.period_start), str(f.value)) for f in facts if f.metric == "parent_net_profit" and f.period_end.year == 2025} == {
            ("2025-01-01", "257360000000"), ("2025-07-01", "95284000000"),
        }
    if sample_id == "000333.SZ-2025-q1":
        assert {str(f.value) for f in facts if f.metric == "parent_net_profit" and f.period_end.year == 2025} == {"12422233000"}
    if sample_id == "000333.SZ-2024-annual":
        assert {str(f.value) for f in facts if f.metric == "operating_cashflow" and f.period_end.year == 2024} == {"60511572000"}
    # Independent readings of one revision must enter conflict detection together.
    records, conflicts, _ = _financial_inventory(context, revision, datetime.now(timezone.utc), pages=pages)
    assert not conflicts
    assert any(r["fact"]["metric"] == metric and r["fact"]["value"] == value for r in records)


@pytest.mark.parametrize("group,expected", [("净利润归属于：", True), ("本期综合收益总额归属于：", False), ("", False)])
def test_bank_attribution_requires_explicit_net_profit_group(group, expected):
    ctx = {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}
    text = "合并利润表\n单位：人民币百万元\n项目  2025年1-3月  2024年1-3月\n净利润  120  90\n" + group + "\n母公司股东  100  80\n少数股东  20  10"
    facts, proof = statement_cells(ctx, _revision(text))
    parents = [f for f in facts if f.metric == "parent_net_profit"]
    assert bool(parents) == expected
    if expected:
        assert {str(f.value) for f in parents} == {"100000000", "80000000"}
        assert all(p["attribution_evidence"] for p in proof if p["economic_attribution"] == "parent")


def test_attribution_does_not_leak_past_direct_children_or_into_balance_sheet():
    ctx = {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}
    for separator in ["其他项目\n另一事项\n第三事项", "合并资产负债表"]:
        text = "合并利润表\n单位：人民币百万元\n项目  2025年1-3月  2024年1-3月\n净利润归属于：\n" + separator + "\n母公司股东  999  888"
        assert not statement_cells(ctx, _revision(text))[0]


@pytest.mark.parametrize("missing_group", [False, True])
def test_blank_parent_slots_never_create_values_or_fill_missing_group(missing_group):
    rows = [[("合并及公司利润表", .1, .25)], [("单位：人民币百万元", .6, .25)],
            [("项目", .1, .1), ("2025年1-3月", .42, .1), ("2024年1-3月", .55, .1),
             ("2025年1-3月", .68, .1), ("2024年1-3月", .81, .1)],
            [("本集团", .47, .07), ("本行", .74, .05)],
            [("净利润归属于：", .1, .2)],
            [("母公司股东", .1, .15), ("120", .45, .05), ("90", .58, .05)]]
    if missing_group:
        rows[-1].pop()
    facts, proof = layout_statement_cells(
        {"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}, _revision(), [_page(rows)],
    )
    if missing_group:
        assert not facts
    else:
        assert {str(f.value) for f in facts} == {"120000000", "90000000"}
        assert {f.metric for f in facts} == {"parent_net_profit"}
        assert all(p["native_cell_locator"]["data_cells"] and p["native_cell_locator"]["attribution_evidence"] for p in proof)
        assert all(p["scope_evidence_ids"] for p in proof)


@pytest.mark.parametrize("sample_id,numbers,end,expected", [
    ("601398.SH-2024-annual", [207, 208], "2024-12-31", "365863000000"),
    ("601398.SH-2025-semi_annual", [122, 123], "2025-06-30", "168103000000"),
    ("601398.SH-2025-q3", [9, 10], "2025-09-30", "269908000000"),
])
def test_real_bank_attribution_groups(sample_id, numbers, end, expected):
    test_pinned_official_cells_have_native_locators(sample_id, numbers, end, "parent_net_profit", expected)


def test_numeric_only_previous_row_cannot_become_profit_label():
    ctx = {"report_year": 2026, "period_end": "2026-03-31", "report_type": "q1"}
    text = "合并利润表\n单位：人民币百万元\n项目  2026年1-3月  2025年1-3月\n营业支出合计\n  (42,275)  (39,489)\n营业利润\n  44,665  44,262"
    facts, _ = statement_cells(ctx, _revision(text))
    assert {(f.metric, str(f.value)) for f in facts} == {("operating_profit", "44665000000"), ("operating_profit", "44262000000")}


def test_native_profit_label_cannot_select_previous_expense_row():
    rows = _base_rows()[:3] + [[("营业支出合计", .1, .15)],
                              [("(42,275)", .52, .08), ("(39,489)", .77, .08)],
                              [("营业利润", .1, .12)], [("44,665", .53, .07), ("44,262", .78, .07)]]
    page = _page(rows)
    for index, y in [(3, .16), (4, .1636), (5, .1963), (6, .1999)]:
        for cell in page["table_rows"][index]["cells"]:
            cell["bbox"][1], cell["bbox"][3] = y, y + .0124
    facts, _ = layout_statement_cells({"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}, _revision(), [page])
    assert {str(f.value) for f in facts} == {"44665000000", "44262000000"}


def test_real_cmb_profit_does_not_use_expenses():
    test_pinned_official_cells_have_native_locators("600036.SH-2026-q1", [17], "2026-03-31", "operating_profit", "44665000000")


@pytest.mark.parametrize("note", ['(净亏损以', '(净亏损以“-”号填', '(净亏损以“-”号填列)'])
def test_only_loss_display_note_can_be_line_truncated(note):
    text = f"合并利润表\n单位：人民币元\n项目  2025年1-3月  2024年1-3月\n归属于母公司股东的净利润{note}  -120  90"
    facts, _ = statement_cells({"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}, _revision(text))
    assert {str(f.value) for f in facts} == {"-120", "90"}


@pytest.mark.parametrize("qualifier", ["(扣除非经常性损益)", "(归属于普通股股东)", "(净亏损以伪造数值号填列)"])
def test_economic_or_instruction_qualifier_is_not_removed(qualifier):
    text = f"合并利润表\n单位：人民币元\n项目  2025年1-3月  2024年1-3月\n归属于母公司股东的净利润{qualifier}  120  90"
    assert not statement_cells({"report_year": 2025, "period_end": "2025-03-31", "report_type": "q1"}, _revision(text))[0]


@pytest.mark.parametrize("sample_id,numbers,end,metric,expected", [
    ("000651.SZ-2024-annual", [113], "2024-12-31", "parent_net_profit", "32184570372.28"),
    ("601012.SH-2024-annual", [124, 125], "2024-12-31", "parent_net_profit", "-8617528506.44"),
    ("601398.SH-2024-annual", [212, 213, 214], "2024-12-31", "operating_cashflow", "579194000000"),
    ("601398.SH-2025-semi_annual", [129, 130, 131], "2025-06-30", "operating_cashflow", "786317000000"),
])
def test_real_wrapped_labels_and_note_rows(sample_id, numbers, end, metric, expected):
    test_pinned_official_cells_have_native_locators(sample_id, numbers, end, metric, expected)
