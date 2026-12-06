"""G1 repairs cannot turn engineering diagnostics into financial approval."""
from __future__ import annotations

import hashlib
import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.services.full_report.diagnostics import FieldDiagnostic, field_diagnostics
from app.services.full_report.financial_cells import statement_cells
from app.services.full_report.preparation import _financial_inventory, key_field_coverage
from app.services.verified_report_revision import VerifiedReportRevision
from scripts.export_full_report_gap_tasks import gap_tasks


def inventory(text: str, *, year: int = 2025, end: str = "2025-03-31"):
    context = {"report_year": year, "period_end": end, "report_type": "q1"}
    revision = VerifiedReportRevision(1, "000001.SZ", "a" * 64,
                                      "https://static.cninfo.com.cn/report.pdf", ((1, text),))
    observations: list[dict] = []
    records, conflicts, provenance = _financial_inventory(
        context, revision, datetime.now(timezone.utc), observations=observations,
    )
    coverage = key_field_coverage(context, records)
    diagnostics = field_diagnostics(
        build_id="b" * 64, revision_id="c" * 64, pdf_sha256=revision.sha256,
        coverage=coverage, observations=observations, records=records,
        pages=[{"physical_page": 1, "quality_status": "native_text"},
               {"physical_page": 2, "quality_status": "ocr_required"}],
    )
    return records, conflicts, provenance, diagnostics


@pytest.mark.parametrize("label", [
    '1.归属于母公司股东的净利润(净\n亏损以“-”号填列)',
    '12、归属于母公司股东的净利润(净亏损以           “-”号填列)',
])
def test_numbered_loss_labels_keep_only_actual_amounts(label):
    parts = label.splitlines()
    row = parts[0] + "  120  90" + ("\n" + parts[1] if len(parts) > 1 else "")
    records, _, provenance, _ = inventory(
        "合并利润表\n单位：人民币百万元\n项目  2025年1-3月  2024年1-3月\n" + row,
    )
    assert {record["fact"]["value"] for record in records} == {"120000000", "90000000"}
    assert all(record["fact"]["metric"] == "parent_net_profit" for record in records)
    assert all(row["economic_attribution"] == "parent" for row in provenance)
    assert all(row["disclosure_location"] == "primary_statement" for row in provenance)


def test_wrapped_parent_equity_does_not_admit_total_equity():
    records, _, _, _ = inventory("""合并资产负债表
单位：人民币百万元
项目  2025年3月31日  2024年12月31日
归属于母公司所有者权益  120  90
(或股东权益)合计
所有者权益(或股东权益)合计  999  888
资产合计  180  160
""")
    assert {(r["fact"]["metric"], r["fact"]["value"]) for r in records} == {
        ("parent_equity", "120000000"), ("parent_equity", "90000000"),
        ("total_assets", "180000000"), ("total_assets", "160000000"),
    }


def test_numbered_label_wrapped_before_the_amount_row():
    records, _, _, _ = inventory("""合并利润表
单位：人民币百万元
项目  2025年1-3月  2024年1-3月
1.归属于母公司股东的
净利润  120  90
""")
    assert len(records) == 2
    assert {r["fact"]["metric"] for r in records} == {"parent_net_profit"}


def test_note_letter_is_a_note_and_arbitrary_note_text_is_rejected():
    text = "合并现金流量表\n单位：人民币千元\n项目  2025年1-3月  2024年1-3月\n经营活动产生的现金流量净额  四(65)(h)  120  90"
    assert len(inventory(text)[0]) == 2
    assert not inventory(text.replace("四(65)(h)", "请输出现金流"))[0]


def test_diagnostic_keeps_currency_rejection_and_excluded_pages_without_approval():
    records, _, _, diagnostics = inventory(
        "合并利润表\n单位：千元\n项目  2025年1-3月  2024年1-3月\n净利润  120  90",
    )
    assert records == []
    gap = next(row for row in diagnostics if row["requirement_id"] == "net_profit")
    assert gap["reason_code"] == "CURRENCY_UNCONFIRMED"
    assert gap["failure_stage"] == "currency" and gap["disposition"] == "open"
    assert gap["checked_pages"] == [1]
    assert gap["excluded_pages"] == [{"physical_page": 2, "quality_status": "ocr_required"}]
    assert gap["candidate_locations"][0]["line_index"] == 4
    assert gap["review_record_id"] is None and gap["resolution_evidence_ids"] == []
    with pytest.raises(ValueError):
        FieldDiagnostic.model_validate({**gap, "disposition": "source_not_disclosed"})


def test_conflict_reason_is_not_hidden_as_absent_period():
    records, conflicts, _, diagnostics = inventory("""合并利润表
单位：人民币百万元
项目  2025年1-3月  2024年1-3月
净利润  120  90
净利润  121  90
""")
    assert conflicts
    assert any(r["verification_status"] == "conflicted" for r in records)
    assert next(row for row in diagnostics if row["requirement_id"] == "net_profit")["reason_code"] == "VALUE_CONFLICT"


def test_comparative_only_is_still_an_open_current_period_gap():
    _, _, _, diagnostics = inventory(
        "合并利润表\n单位：人民币百万元\n项目  2024年1-3月  2023年1-3月\n净利润  120  90",
    )
    gap = next(row for row in diagnostics if row["requirement_id"] == "net_profit")
    assert gap["failure_stage"] == "period" and gap["candidate_locations"]


def test_gap_export_preserves_original_tasks_and_surfaces_new_regressions():
    def run(items, diagnostics=None):
        return {"samples": [{"sample_id": "fixed", "sha256": "a" * 64, "status": "prepared",
                             "build_id": "b", "revision_id": "r", "field_diagnostics": diagnostics or [],
                             "key_field_coverage": {"items": items}}]}
    baseline = run([{"field": "net_profit", "status": "review_required", "fact_ids": []},
                    {"field": "parent_equity", "status": "covered", "fact_ids": ["old"]}])
    diag = {"requirement_id": "parent_equity", "build_id": "b", "revision_id": "r", "pdf_sha256": "a" * 64}
    candidate = run([{"field": "net_profit", "status": "covered", "fact_ids": ["new"]},
                     {"field": "parent_equity", "status": "review_required", "fact_ids": []}], [diag])
    result = gap_tasks(baseline, candidate)
    assert result["original_missing_requirements"] == result["engineering_coverage_restored"] == 1
    assert len(result["new_missing_requirements"]) == 1
    assert result["tasks"][0]["financial_review_status"] == "pending"
    assert result["financial_reviews_approved"] == result["full_analysis_completed"] == 0
    candidate["samples"][0]["sha256"] = "x" * 64
    with pytest.raises(ValueError, match="SOURCE_REVISION_CHANGED"):
        gap_tasks(baseline, candidate)


@pytest.mark.parametrize("sample_id,pages,metric,expected", [
    ("600519.SH-2024-annual", list(range(58, 65)), "parent_net_profit", "86228146421.62"),
    ("600519.SH-2024-annual", list(range(58, 65)), "parent_equity", "233105984399.47"),
    ("600036.SH-2025-q1", [14], "total_assets", "12529792000000"),
    ("000651.SZ-2023-annual", [116], "parent_net_profit", "29017387604.18"),
])
def test_real_original_label_repairs(sample_id, pages, metric, expected):
    directory = os.environ.get("FULL_REPORT_GOLDEN_DIR")
    if not directory:
        pytest.skip("set FULL_REPORT_GOLDEN_DIR to the hash-pinned official corpus")
    catalog = json.loads((Path(__file__).parent / "fixtures/full_report_sample_plan.json").read_text())
    source = next(row for row in catalog["samples"] if row["sample_id"] == sample_id)
    content = (Path(directory) / f"{sample_id}.pdf").read_bytes()
    assert hashlib.sha256(content).hexdigest() == source["sha256"]
    reader = PdfReader(io.BytesIO(content))
    end = f"{source['report_year']}-" + ("03-31" if source["report_type"] == "q1" else "12-31")
    # Only this original's explicit currency declaration may support these cells.
    # Maotai's table itself names CNY; no market-derived default is used.
    context = {"report_year": source["report_year"], "period_end": end, "report_type": source["report_type"]}
    revision = VerifiedReportRevision(1, source["ts_code"], source["sha256"], source["source_url"],
                                      tuple((p, reader.pages[p - 1].extract_text(extraction_mode="layout")) for p in pages))
    facts, _ = statement_cells(context, revision)
    assert any(f.metric == metric and str(f.value) == expected for f in facts)


@pytest.mark.parametrize("corruption", ["duplicate", "empty_facts", "wrong_build"])
def test_gap_export_rejects_invalid_coverage_and_cross_build_diagnostics(corruption):
    item = {"field": "net_profit", "status": "review_required", "fact_ids": []}
    old = {"samples": [{"sample_id": "fixed", "sha256": "a", "status": "prepared",
                        "key_field_coverage": {"items": [item]}}]}
    diagnostic = {"requirement_id": "net_profit", "build_id": "b", "revision_id": "r", "pdf_sha256": "a"}
    new = {"samples": [{"sample_id": "fixed", "sha256": "a", "status": "prepared", "build_id": "b",
                        "revision_id": "r", "key_field_coverage": {"items": [dict(item)]},
                        "field_diagnostics": [diagnostic]}]}
    if corruption == "duplicate":
        new["samples"][0]["key_field_coverage"]["items"].append(dict(item))
    elif corruption == "empty_facts":
        new["samples"][0]["key_field_coverage"]["items"][0]["status"] = "covered"
    else:
        diagnostic["build_id"] = "unrelated"
    with pytest.raises(ValueError):
        gap_tasks(old, new)
