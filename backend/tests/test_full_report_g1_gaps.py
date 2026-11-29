"""Coverage expansion must preserve period, currency, scope and original binding."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import os

import pytest
from pypdf import PdfReader

from app.services.full_report.financial_cells import FINANCIAL_CELL_VERSION, statement_cells
from app.services.full_report.parser import extract_full_report, report_identity
from app.services.full_report.preparation import _financial_inventory, key_field_coverage
from app.services.verified_report_revision import VerifiedReportRevision
from tests.test_chat_review_r9 import _write_pdf


def _cells(text, *, year=2025, end="2025-03-31", kind="q1"):
    return statement_cells({"report_year": year, "period_end": end, "report_type": kind},
                           VerifiedReportRevision(1, "000001.SZ", "a" * 64,
                                                  "https://static.cninfo.com.cn/report.pdf", ((1, text),)))


def test_bank_native_unit_notes_and_spaced_quarter_headers():
    facts, provenance = _cells("""合并利润表
货币单位：人民币百万元
项  目                  2025 年 1-3月    2024 年 1-3月
一、营业收入             38,770          45,098
六、净利润               14,932          14,602
""")
    assert {(fact.metric, fact.period_end.year, str(fact.value)) for fact in facts} == {
        ("revenue", 2025, "38770000000"), ("revenue", 2024, "45098000000"),
        ("net_profit", 2025, "14932000000"), ("net_profit", 2024, "14602000000"),
    }
    assert all(row["currency_evidence"] and row["header"] and row["scope_evidence"] for row in provenance)
    assert all(fact.evidence[0].extraction_version == FINANCIAL_CELL_VERSION for fact in facts)


def test_mixed_company_columns_are_never_published_as_group_values():
    def row(label, *values):
        return label.ljust(24) + "".join(str(value).ljust(18) for value in values)
    text = "\n".join([
        "2024年度合并及公司利润表", "单位：人民币千元",
        row("项目", "2024年度", "2023年度", "2024年度", "2023年度"),
        row("", "合并", "合并", "公司", "公司"),
        row("归属于母公司股东的", "", "", "", ""),
        row("净利润", "120", "100", "999", "888"),
    ])
    facts, provenance = _cells(text, year=2024, end="2024-12-31", kind="annual")
    assert {(fact.metric, fact.period_end.year, str(fact.value)) for fact in facts} == {
        ("parent_net_profit", 2024, "120000"), ("parent_net_profit", 2023, "100000"),
    }
    assert all(row["column_scope_evidence"] for row in provenance)
    assert not _cells(text.replace(row("", "合并", "合并", "公司", "公司"), ""),
                      year=2024, end="2024-12-31", kind="annual")[0]


def test_split_balance_sheet_dates_preserve_actual_point_in_time():
    facts, _ = _cells("""合并资产负债表
单位：人民币百万元
项目   附注    2025年          2024年
              3月31日        12月31日
资产总计        100           90
""")
    assert {(str(fact.period_end), fact.period_start, fact.basis, str(fact.value)) for fact in facts} == {
        ("2025-03-31", None, "point_in_time", "100000000"),
        ("2024-12-31", None, "point_in_time", "90000000"),
    }


@pytest.mark.parametrize("unit", ["单位：千元", "单位：美元", "单位：千元 币种：美元"])
def test_no_currency_guess_from_market_or_amounts(unit):
    text = f"合并利润表\n{unit}\n项目  2025年1-3月  2024年1-3月\n净利润  10  9"
    assert _cells(text)[0] == []


def test_explicit_global_currency_cannot_override_foreign_statement_unit():
    text = "本公司编制本财务报表时所采用的货币为人民币。\n合并利润表\n单位：美元\n项目  2025年1-3月  2024年1-3月\n净利润  10  9"
    assert not _cells(text)[0]


def test_negative_cashflow_and_a_single_space_between_amounts():
    facts, _ = _cells("合并现金流量表\n货币单位：人民币百万元\n项目  2025年1-3月  2024年1-3月\n经营活动(使用)/产生的现金流量净额  (21,382) 109,156")
    assert [str(fact.value) for fact in facts] == ["-21382000000", "109156000000"]


def test_ambiguous_quarter_and_cumulative_columns_remain_unpublished():
    text = """合并及银行利润表
截至2025年9月30日止九个月
单位：人民币百万元
             本集团                                本行
             截至9月30日止九个月     自7月1日至9月30日止三个月
项目   2025年   2024年   2025年   2024年   2025年   2024年   2025年   2024年
净利润   100   90   30   20   999   888   777   666
"""
    assert not _cells(text, end="2025-09-30", kind="q3")[0]


@pytest.mark.parametrize("range_above", [True, False])
def test_multilevel_period_headers_do_not_merge_quarter_with_cumulative(range_above):
    years = "项目             2025年       2024年       2025年       2024年"
    ranges = "                 1-9月期间                 7-9月期间"
    header = [ranges, years] if range_above else [years, "                 1-9月        1-9月        7-9月        7-9月"]
    text = "\n".join(["合并利润表", "单位：人民币百万元", *header, "净利润  100  90  30  20"])
    facts, provenance = _cells(text, end="2025-09-30", kind="q3")
    assert {(str(fact.period_start), str(fact.period_end), str(fact.value)) for fact in facts} == {
        ("2025-01-01", "2025-09-30", "100000000"), ("2024-01-01", "2024-09-30", "90000000"),
        ("2025-07-01", "2025-09-30", "30000000"), ("2024-07-01", "2024-09-30", "20000000"),
    }
    assert all(row["header"]["period_evidence"] for row in provenance)


def test_repeated_bare_years_without_period_evidence_are_not_guessed():
    text = "合并利润表\n截至2025年9月30日止九个月\n单位：人民币百万元\n项目  2025年  2024年  2025年  2024年\n净利润  100  90  30  20"
    assert not _cells(text, end="2025-09-30", kind="q3")[0]


def test_g1_does_not_import_request_scoped_facts_from_multiyear_summary():
    summary = "本集团主要会计数据及财务指标\n单位：百万元 币种：人民币\n项目  2025年1-6月  2024年1-6月  2023年1-6月\n归属于本行股东的净利润  100  90  80"
    statement = "合并利润表\n单位：人民币百万元\n项目  2025年1-6月  2024年1-6月\n本行股东的净利润  100  90"
    revision = VerifiedReportRevision(1, "600036.SH", "a" * 64, "https://static.cninfo.com.cn/report.pdf", ((7, summary), (92, statement)))
    context = {"report_id": 1, "ts_code": "600036.SH", "market": "CN", "report_year": 2025,
               "report_type": "semi", "period_end": "2025-06-30", "disclosure_date": "2025-08-30"}
    records, conflicts, _ = _financial_inventory(context, revision, datetime.now(timezone.utc))
    assert not conflicts
    assert {(row["fact"]["period_end"], row["fact"]["value"]) for row in records} == {
        ("2025-06-30", "100000000"), ("2024-06-30", "90000000"),
    }
    assert all(row["fact"]["evidence"][0]["page_start"] == 92 for row in records)


def test_one_verified_metric_is_not_key_statement_coverage():
    facts, _ = _cells("合并资产负债表\n单位：人民币百万元\n项目  2025年3月31日  2024年12月31日\n资产总计  100  90")
    records = [{"verification_status": "verified", "fact": fact.model_dump(mode="json")} for fact in facts]
    coverage = key_field_coverage({"report_year": 2025, "period_end": "2025-03-31"}, records)
    assert coverage["covered"] == 1 and not coverage["complete"]
    assert next(item for item in coverage["items"] if item["field"] == "parent_net_profit")["status"] == "review_required"
    records[0]["verification_status"] = "conflicted"
    assert key_field_coverage({"report_year": 2025, "period_end": "2025-03-31"}, records)["covered"] == 0


def test_cover_without_period_can_use_recovered_formal_footer_but_not_wrong_cover():
    result = {"pages": [
        {"physical_page": 1, "text": "招商銀行股份有限公司\n股票代碼：600036"},
        {"physical_page": 2, "text": "招商银行股份有限公司2024年度报告(A股)\n目录"},
    ]}
    context = {"ts_code": "600036.SH", "report_year": 2024, "report_type": "annual"}
    assert report_identity(result, context) == ([1, 2], "printed_security_code")
    result["pages"][0]["text"] += "\n2023年度报告"
    with pytest.raises(ValueError, match="REPORT_IDENTITY_MISMATCH"):
        report_identity(result, context)


def test_wrong_cover_code_cannot_be_overridden_by_a_comparison_in_the_body():
    result = {"pages": [
        {"physical_page": 1, "text": "2024年度报告\n股票代码：000001"},
        {"physical_page": 2, "text": "股票代码：600036\n2024年度报告"},
    ]}
    with pytest.raises(ValueError, match="REPORT_IDENTITY_MISMATCH"):
        report_identity(result, {"ts_code": "600036.SH", "report_year": 2024, "report_type": "annual"})


def test_short_legible_native_cover_does_not_request_ocr(tmp_path):
    pdf = tmp_path / "cover.pdf"
    _write_pdf(pdf, [["招商银行2024年度报告", "股票代码：600036"]])
    assert extract_full_report(pdf.read_bytes())["pages"][0]["quality_status"] == "native_text"


def test_native_font_recovery_retains_original_text_hash(tmp_path, monkeypatch):
    from pypdf._page import PageObject
    original = tmp_path / "font-map.pdf"
    _write_pdf(original, [["招商银行2024年度报告", "业务与财务报表附注中的现金流量与利润质量。" * 12]])
    monkeypatch.setattr(PageObject, "extract_text", lambda *args, **kwargs: "ၬᇗགӧ\ufffd" * 100)
    parsed = extract_full_report(original.read_bytes())
    page = parsed["pages"][0]
    assert page["text_extraction_method"] == "pdfminer_layout_recovery"
    assert "招商银行" in page["text"]
    assert page["original_text_sha256"] != page["text_sha256"]
    assert page["processing_status"] == "awaiting_analysis"


def test_real_mixed_statement_excludes_parent_and_restores_wrapped_profit():
    directory = os.environ.get("FULL_REPORT_GOLDEN_DIR")
    if not directory:
        pytest.skip("set FULL_REPORT_GOLDEN_DIR to the hash-pinned official corpus")
    sample_id = "000333.SZ-2024-annual"
    catalog = json.loads((Path(__file__).parent / "fixtures/full_report_sample_plan.json").read_text())
    source = next(row for row in catalog["samples"] if row["sample_id"] == sample_id)
    content = (Path(directory) / (sample_id + ".pdf")).read_bytes()
    assert hashlib.sha256(content).hexdigest() == source["sha256"]
    reader = PdfReader(__import__("io").BytesIO(content))
    revision = VerifiedReportRevision(1, source["ts_code"], source["sha256"], source["source_url"],
                                      ((158, reader.pages[157].extract_text(extraction_mode="layout")),))
    facts, _ = statement_cells({"report_year": 2024, "period_end": "2024-12-31", "report_type": "annual"}, revision)
    assert {(str(fact.period_end), str(fact.value)) for fact in facts if fact.metric == "parent_net_profit"} == {
        ("2024-12-31", "38537237000"), ("2023-12-31", "33719935000"),
    }
