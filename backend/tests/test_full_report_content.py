"""Business-content regressions use fixed offline claims, never a live model."""
from __future__ import annotations

from uuid import UUID
from unittest.mock import AsyncMock

import pytest

from app.services.full_report.analysis_contracts import CONTENT_VERSION, MODULE_IDS
from app.services.full_report.analysis_validation import VALIDATOR_VERSION, validate_claim
from app.services.full_report.content_readiness import TOPICS, content_assessment
from app.services.full_report.formulas import calculate
from app.services.report_fact_publication import ReportFact
from tests.test_full_report_analysis import bundle_fixture, claim_fixture, origin_for
from tests.test_full_report_analysis import analysis_env, create  # noqa: F401
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def fact(fid, metric, year=2025, value="100", **changes):
    return {"fact_id": fid, "metric": metric, "ts_code": "600036.SH", "scope": "consolidated",
            "basis": "cumulative", "currency": "CNY", "unit": "CNY", "value": value,
            "period_start": f"{year}-01-01", "period_end": f"{year}-12-31",
            "operation": "reported", "evidence": [{"report_id": 1, "pdf_sha256": "b" * 64}], **changes}


def claim(cid, text, facts=(), *, kind="judgment", quote=None, **changes):
    return {"claim_id": cid, "kind": kind, "text": text, "reasoning": text + "对应经营变化，可能影响判断。",
            "limitations": "尚需核对收入、利润与现金口径，不能推定因果。", "fact_ids": list(facts), "depends_on": [],
            "evidence": [{"ref": "p1:source", "quote": quote or text, "page": 1, "pdf_sha256": "b" * 64}],
            "validation": {"references": "passed", "numbers": "bound_to_machine_verified_facts",
                           "validator_version": VALIDATOR_VERSION, "semantic_support": "model_checked_not_human_approved"},
            "support_review": {"supported": True, "topic_support": [
                {"topic_id": f"{t.module}.{t.key}", "supported": True} for t in TOPICS]}, **changes}


def bundle():
    return {"template": "non_financial", "binding": {"pdf_sha256": "b" * 64},
            "identity": {"period_end": "2025-12-31"}, "facts": {
                "rev": fact("rev", "revenue"), "old": fact("old", "revenue", 2024, "80"),
                "profit": fact("profit", "net_profit"), "cash": fact("cash", "operating_cashflow"),
            }}


def assessment(b, module, claims):
    return content_assessment(b, [{"module": module, "claims": claims}], {"groups": {}})


def topic(result, key):
    return next(t for t in result["topic_coverage"] if t["topic_id"] == key)


def test_nine_nonempty_chapters_and_four_groups_do_not_imply_content_ready():
    repeated = claim("cash", "经营现金流与回款匹配", ["cash"])
    chapters = [{"module": m, "claims": [repeated]} for m in MODULE_IDS]
    result = content_assessment(bundle(), chapters, {"groups": {g: repeated for g in (
        "operations", "profit_quality", "cash_capital", "material_risks")}})
    assert result["content_contract_version"] == CONTENT_VERSION
    assert result["content_readiness"] == "partial"
    assert topic(result, "M02.revenue")["status"] == "evidence_gap"
    assert topic(result, "M03.cash_profit")["status"] == "evidence_gap"
    assert topic(result, "M07.research")["status"] == "evidence_gap"


def test_topic_label_in_model_text_cannot_replace_a_topical_original():
    c = claim("revenue", "营业收入变化影响经营", ["rev", "old"], quote="经营现金流与回款匹配")
    result = assessment(bundle(), "M02", [c])
    assert topic(result, "M02.revenue")["status"] == "evidence_gap"


def test_income_comparison_requires_two_same_basis_periods_and_interpretation():
    c = claim("revenue", "营业收入变化影响经营", ["rev", "old"])
    assert topic(assessment(bundle(), "M02", [c]), "M02.revenue")["status"] == "supported"
    for key, value in (("scope", "issuer_disclosed"), ("currency", None), ("basis", "single_quarter"),
                       ("period_end", "2024-06-30"), ("unit", "percent")):
        b = bundle(); b["facts"]["old"][key] = value
        assert topic(assessment(b, "M02", [c]), "M02.revenue")["status"] == "evidence_gap"
    assert topic(assessment(bundle(), "M02", [{**c, "kind": "reported"}]), "M02.revenue")["status"] == "evidence_gap"


def test_cash_profit_relationship_requires_judgment_and_comparable_profit():
    c = claim("quality", "经营现金与净利润的关系影响盈利质量", ["cash", "profit"])
    assert topic(assessment(bundle(), "M03", [c]), "M03.cash_profit")["status"] == "supported"
    assert topic(assessment(bundle(), "M03", [{**c, "kind": "reported"}]), "M03.cash_profit")["status"] == "evidence_gap"
    b = bundle(); b["facts"]["profit"]["metric"] = "parent_net_profit"
    assert topic(assessment(b, "M03", [c]), "M03.cash_profit")["status"] == "evidence_gap"
    c["limitations"] = "归母利润与合并现金口径不同，不能直接替代。"
    assert topic(assessment(b, "M03", [c]), "M03.cash_profit")["status"] == "supported"


def test_proposed_dividend_is_not_paid_cash_and_na_is_not_a_model_escape():
    c = claim("dividend", "分红预案可能影响资本配置")
    c["status"] = "not_applicable"
    result = assessment(bundle(), "M07", [c])
    assert topic(result, "M07.dividends")["status"] == "evidence_gap"
    assert all(r["status"] != "not_applicable" for r in result["topic_coverage"])


def test_not_applicable_requires_frozen_formal_template_basis():
    b = bundle(); b["template"] = "bank"; b["requirements"] = {"M07": ["bank_capital_allocation", "dividends"]}
    assert topic(assessment(b, "M07", []), "M07.research")["status"] == "evidence_gap"
    b["template_release_id"] = "formal-signed-fixture"
    row = topic(assessment(b, "M07", []), "M07.research")
    assert row["status"] == "not_applicable" and "formal-signed-fixture" in row["applicability_basis"]
    assert row["claim_ids"] == []


def test_general_support_or_generic_limits_do_not_replace_topic_review():
    c = claim("one", "业务模式影响收入来源")
    for changes in ({"support_review": {"supported": True}}, {"limitations": "注意风险，谨慎判断。"}):
        assert topic(assessment(bundle(), "M01", [{**c, **changes}]), "M01.business")["status"] == "evidence_gap"


def test_bank_uses_funding_and_credit_cost_instead_of_industrial_cash_score():
    b = bundle(); b["template"] = "bank"
    c = claim("bank", "信用成本影响净利息收入，需结合拨备判断")
    row = topic(assessment(b, "M03", [c]), "M03.cash_profit")
    assert row["status"] == "supported" and "银行" in row["label"]


def test_cross_chapter_repetition_is_one_source_even_with_distinct_ids_and_refs():
    first = claim("one", "业务模式与营业收入变化可能影响经营", ["rev", "old"])
    second = {**first, "claim_id": "two", "evidence": [{**first["evidence"][0], "ref": "p2:copy"}]}
    combined = claim("synthesis", "收入业务关系影响经营", ["rev", "old"], depends_on=["one", "two"])
    result = content_assessment(bundle(), [{"module": "M01", "claims": [first]},
                                          {"module": "M02", "claims": [second]}], {"groups": {"operations": combined}})
    assert result["synthesis_coverage"][0]["status"] == "evidence_gap"


def test_distinct_topical_evidence_can_support_a_cross_chapter_group():
    first = claim("business", "业务模式与收入来源影响经营")
    second = claim("revenue", "营业收入变化影响经营", ["rev", "old"])
    combined = claim("synthesis", "收入来源与经营变化有关联", ["rev", "old"], depends_on=["business", "revenue"])
    result = content_assessment(bundle(), [{"module": "M01", "claims": [first]},
                                          {"module": "M02", "claims": [second]}], {"groups": {"operations": combined}})
    assert result["synthesis_coverage"][0]["status"] == "supported"
    assert result["content_readiness"] == "partial"  # Other required themes remain missing.


def test_duplicated_row_ids_do_not_create_distinct_economic_support():
    b = bundle(); b["facts"]["duplicate"] = {**b["facts"]["rev"], "fact_id": "duplicate"}
    first = claim("one", "业务模式与营业收入变化可能影响经营", ["rev", "old"])
    second = claim("two", first["text"], ["rev", "old", "duplicate"])
    combined = claim("synthesis", "经营变化涉及收入来源", depends_on=["one", "two"])
    result = content_assessment(b, [{"module": "M01", "claims": [first]},
                                    {"module": "M02", "claims": [second]}], {"groups": {"operations": combined}})
    assert result["synthesis_coverage"][0]["status"] == "evidence_gap"


def test_unvalidated_or_wrong_revision_claim_cannot_receive_topic_support():
    c = claim("one", "业务模式影响收入来源")
    for changes in ({"validation": {}}, {"support_review": {"supported": False}},
                    {"evidence": [{"ref": "p1", "quote": c["text"], "pdf_sha256": "x"}]}):
        assert topic(assessment(bundle(), "M01", [{**c, **changes}]), "M01.business")["status"] == "evidence_gap"


def test_table_context_keeps_headers_units_period_and_exact_row_on_the_claim():
    b, fid = bundle_fixture()
    c, errors = validate_claim(claim_fixture(b, text="经营现金流为{{fact:" + fid + "}}。", fact_ids=[fid]), b)
    assert not errors
    binding = next(e["fact_binding"] for e in c["evidence"] if e.get("fact_binding"))
    assert binding["column_label"] == "2025年度" and binding["raw_unit"] == "元"
    assert binding["row_label"] == "经营活动产生的现金流量净额" and binding["period_end"] == "2025-12-31"
    assert binding["printed_page"] is None


def test_read_order_ambiguity_cannot_publish_a_number_without_bound_table_context():
    b, fid = bundle_fixture()
    span = b["units"][0]["segments"][0]
    span["text"] = "经营活动产生的现金流量净额 100 90"
    origin_for(b, fid)["raw_row"] = "经营活动产生的现金流量净额 90 100"
    published, errors = validate_claim(claim_fixture(b, text="经营现金流为{{fact:" + fid + "}}。", fact_ids=[fid],
                                                     citations=[{"ref": span["ref"], "quote": span["text"]}]), b)
    assert published is None and "FINANCIAL_TABLE_CONTEXT_NOT_LOCATED" in errors


@pytest.mark.parametrize("missing", ["header", "currency_evidence", "unit_evidence", "selected_period"])
def test_ambiguous_table_is_not_admitted_to_the_model(missing):
    from app.services.full_report.analysis_evidence import make_bundle
    b, fid = bundle_fixture()
    origin = {k: v for k, v in origin_for(b, fid).items() if k != missing}
    new = make_bundle({"template": "non_financial", "requirements": {}, "financial_cell_provenance": [origin],
                       "facts": [{"verification_status": "verified", "fact": b["facts"][fid]}]},
                      [{"physical_page": 1, "quality_status": "native_text", "blocks": []}], b["identity"], b["binding"], [])
    assert not new["facts"]
    assert any(g["code"] == "MACHINE_FACT_ADMISSION_REJECTED" for g in new["gaps"])


def test_comparison_formula_uses_decimal_and_rejects_wrong_basis_or_negative_base():
    b, fid = bundle_fixture()
    current = ReportFact.model_validate({**b["facts"][fid], "metric": "revenue", "value": "100.01"})
    evidence = current.evidence[0].model_copy(update={"period_start": current.period_start.replace(year=2024),
                                                     "period_end": current.period_end.replace(year=2024)})
    previous = current.model_copy(update={"fact_id": "d" * 64, "value": current.value.__class__("80"),
                                         "period_start": evidence.period_start, "period_end": evidence.period_end,
                                         "evidence": (evidence,)})
    assert calculate("year_on_year_change", (current, previous), template="non_financial")["value_decimal"] == "25.012500"
    for bad in (previous.model_copy(update={"basis": "single_quarter"}), previous.model_copy(update={"value": -1})):
        with pytest.raises(ValueError):
            calculate("year_on_year_change", (current, bad), template="non_financial")


@pytest.mark.asyncio
async def test_engine_commits_partial_for_nine_chapter_repetition_without_model_dispatch(analysis_env, monkeypatch):
    from app.services.full_report import analysis_engine as engine, analysis_store as store
    e = analysis_env
    created = await create(e)
    run = await store.claim_job("content-offline", sessions=e.sessions)
    repeated = claim("cash", "经营现金与回款匹配")
    async def fake_unit(run, unit, **kwargs):
        return {"unit_id": unit["unit_id"], "pages": sorted({s["page"] for s in unit["segments"]}),
                "processed_refs": [s["ref"] for s in unit["segments"]], "claims": [], "gaps": [], "rejected": []}
    monkeypatch.setattr(engine, "_unit", fake_unit)
    monkeypatch.setattr(engine, "_chapters", AsyncMock(return_value=[{"module": m, "claims": [repeated], "gaps": []} for m in MODULE_IDS]))
    monkeypatch.setattr(engine, "_synthesis", AsyncMock(return_value={"groups": {g: repeated for g in (
        "operations", "profit_quality", "cash_capital", "material_risks")}, "gaps": []}))
    model = AsyncMock(side_effect=AssertionError("Live model forbidden"))
    monkeypatch.setattr(engine, "generate", model)
    await engine.execute(run, sessions=e.sessions)
    saved = await store.get_run(e.users["admin"], UUID(created["run_id"]), sessions=e.sessions)
    assert saved["status"] == "partial" and saved["result"]["content_readiness"] == "partial"
    assert saved["content_assessment"]["status"] == "partial"
    assert saved["full_analysis_complete"] is False and saved["model_usage"]["registered_calls"] == 0
    model.assert_not_called()


@pytest.mark.asyncio
async def test_old_result_is_unassessed_without_changing_snapshot(analysis_env):
    from app.services.full_report import analysis_store as store
    from app.services.full_report.parser import digest
    e = analysis_env; created = await create(e)
    run = await store.claim_job("legacy-offline", sessions=e.sessions)
    old = {"notice": "historical immutable result", "audience": "internal",
           "release_eligible": False, "full_analysis_complete": False}
    await store.checkpoint(run.id, run.generation, "result", old, sessions=e.sessions)
    await store.finish(run.id, run.generation, "partial", sessions=e.sessions)
    saved = await store.get_run(e.users["admin"], UUID(created["run_id"]), sessions=e.sessions)
    assert saved["content_assessment"]["status"] == "unassessed"
    assert saved["result"] == old and saved["result_sha256"] == digest(old)
