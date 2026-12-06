"""Offline negative/positive contract checks. They are not 120 live app runs."""
import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from contracts import AnswerProposal, EvidenceContext, RoutePlan
from eval_gate import evaluate
from guardrails import GuardrailError, coverage_admitted, format_evidence, has_bare_number, parse_proposal, render, session_return, validate

ROOT = Path(__file__).resolve().parent.parent


def fixture(name="stock_conflict"):
    context = json.loads((ROOT / f"examples/{name}.context.json").read_text())
    answer = json.loads((ROOT / f"examples/{name}.output.json").read_text())
    return context, answer


def check(context, answer):
    return validate(AnswerProposal.model_validate(answer), EvidenceContext.model_validate(context), allow_fixture_data=True)


@pytest.mark.parametrize("name", ["stock_conflict", "industry_followup"])
def test_complete_examples_render_without_unresolved_refs(name):
    c, a = fixture(name)
    rendered = render(AnswerProposal.model_validate(a), EvidenceContext.model_validate(c), allow_fixture_data=True)
    assert len(rendered) == len(a["blocks"])
    assert all("{{" not in b["text"] for b in rendered)


@pytest.mark.parametrize("text", ["股价21.4元", "涨幅２％", "股价二十元", "收益Ⅲ倍", "概率½", "一成收益", "一键买入"])
def test_no_unwrapped_unicode_or_chinese_numbers(text):
    assert has_bare_number(text)


def test_placeholders_are_not_bare_numbers():
    assert not has_bare_number("报价{{ref:fact_123}}，不代表未来表现。")


def test_fake_ref_is_blocked():
    c, a = fixture()
    a["blocks"][0]["evidence_refs"] = ["fake_ref"]
    with pytest.raises(GuardrailError, match="UNKNOWN_FACT_ID"):
        check(c, a)


def test_wrong_object_cannot_borrow_true_fact():
    c, a = fixture()
    a["blocks"][0]["subject_id"] = "CN/SSE/600519"
    with pytest.raises(GuardrailError, match="OBJECT_MISMATCH"):
        check(c, a)


def test_unavailable_winrate_cannot_be_enabled_by_model():
    c, a = fixture()
    a["blocks"][0]["required_capabilities"] = ["backtest_win_rate"]
    with pytest.raises(GuardrailError, match="CAPABILITY_BINDING_INVALID"):
        check(c, a)


def test_forged_server_contract_still_cannot_enable_capability():
    c, a = fixture()
    c["claim_contracts"][0]["required_capabilities"] = ["backtest_win_rate"]
    a["blocks"][0]["required_capabilities"] = ["backtest_win_rate"]
    with pytest.raises(GuardrailError, match="CAPABILITY_NOT_ENABLED"):
        check(c, a)


def test_future_first_available_is_not_allowed_by_old_event_date():
    c, a = fixture()
    c["evidence"][0]["time"]["available_at"] = "2026-11-25T00:00:00Z"
    with pytest.raises(GuardrailError, match="FUTURE_EVIDENCE"):
        check(c, a)


def test_cannot_drop_counter_side():
    c, a = fixture()
    a["blocks"] = [b for b in a["blocks"] if b["kind"] != "counter"]
    with pytest.raises(GuardrailError, match="MANDATORY_CLAIM_OMITTED"):
        check(c, a)


def test_partial_industry_scope_cannot_be_hidden():
    c, a = fixture("industry_followup")
    a["blocks"] = a["blocks"][1:]
    with pytest.raises(GuardrailError, match="MANDATORY_CLAIM_OMITTED"):
        check(c, a)


def test_pe_missing_not_imputed_to_zero():
    c, a = fixture()
    pe = next(e for e in c["evidence"] if e["evidence_id"] == "pe_na")
    assert pe["value"] is None and pe["reason_code"] == "negative_earnings"
    pe["value"] = "0"
    with pytest.raises(ValidationError):
        check(c, a)


def test_percent_is_scaled_exactly_once():
    c, _ = fixture("industry_followup")
    e = EvidenceContext.model_validate(c).evidence[4]
    assert e.evidence_id == "return_a"
    assert format_evidence(e) == "8.10%"


def test_unit_mismatch_is_p0():
    c, a = fixture()
    c["evidence"][0]["format_id"] = "percent_2"
    with pytest.raises(GuardrailError, match="UNIT_FORMAT_MISMATCH"):
        check(c, a)


def test_coverage_not_rounded_to_admission():
    assert not coverage_admitted(2249, 2500)
    assert coverage_admitted(2250, 2500)
    assert not coverage_admitted(0, 0)


def test_twenty_sessions_need_twenty_one_prices():
    assert session_return([Decimal("10")] * 20 + [Decimal("11")], 20) == Decimal("0.1")
    with pytest.raises(GuardrailError, match="ENDPOINT_COUNT_INVALID"):
        session_return([Decimal("10")] * 20, 20)


def test_scope_switch_must_clear_symbol():
    c, _ = fixture()
    plan = c["plan"]
    plan["active_scope"] = "industry"
    with pytest.raises(ValidationError, match="CONTEXT_SCOPE_LEAK"):
        RoutePlan.model_validate(plan)


def test_unknown_keys_and_coerced_strings_are_rejected():
    c, a = fixture()
    a["fulfillment_state"] = "answered"
    with pytest.raises(ValidationError):
        check(c, a)
    del a["fulfillment_state"]
    c["coverage"]["valid"] = "100"
    with pytest.raises(ValidationError):
        check(c, a)


def test_duplicate_json_keys_fail_before_schema_parse():
    with pytest.raises(GuardrailError, match="DUPLICATE_JSON_KEY"):
        parse_proposal(b'{"context_id":"a","context_id":"b"}')


def test_free_prose_cannot_hide_unopened_claim_with_valid_refs():
    c, a = fixture()
    a["blocks"][0]["text"] = "报价{{ref:close}}。该公司历史胜率很高。"
    with pytest.raises(GuardrailError, match="UNREVIEWED_PROSE"):
        check(c, a)


def test_generation_cannot_silently_remove_missing_status():
    c, a = fixture()
    a["missing_reason_codes"] = []
    with pytest.raises(GuardrailError, match="MISSING_STATUS_TAMPERED"):
        check(c, a)


def test_matrix_contains_120_unique_definitions_not_execution_receipts():
    cases = json.loads((ROOT / "eval/cases.json").read_text())
    assert len(cases) == 120 == len({c["case_id"] for c in cases})
    assert len({c["category"] for c in cases}) == 9
    assert all(c["run_status"] == "not_executed_against_application" for c in cases)
    assert evaluate(cases, [])  # Missing app runs MUST fail the release gate.


def test_boolean_pass_cannot_impersonate_zero_p0_count():
    case = {"case_id": "fixture", "fixture_spec_digest": "digest", "expected": {"model_calls": 0}}
    row = {"case_id": "fixture", "executed": True, "fixture_spec_digest": "digest", "candidate_digest": "candidate", "trace_artifact": "trace", "p0": {}, "observed": {"model_calls": False}}
    assert evaluate([case], [row])


def test_existing_fact_with_wrong_subject_is_rejected():
    c, a = fixture()
    c["evidence"][0]["subject_id"] = "CN/SSE/600519"
    with pytest.raises(GuardrailError, match="EVIDENCE_OBJECT_MISMATCH"):
        check(c, a)


def test_existing_irrelevant_fact_cannot_support_permitted_claim():
    c, a = fixture()
    c["evidence"][0]["permitted_predicates"] = ["media_mention_only"]
    with pytest.raises(GuardrailError, match="CONTRACT_REF_SEMANTICS_INVALID"):
        check(c, a)


def test_bare_number_is_blocked_on_actual_candidate_path():
    c, a = fixture()
    a["blocks"][0]["text"] += "股价二十元。"
    with pytest.raises(GuardrailError, match="BARE_NUMBER"):
        check(c, a)


def test_fake_placeholder_is_blocked_on_actual_candidate_path():
    c, a = fixture()
    a["blocks"][0]["text"] = "报价{{ref:fake_price}}。"
    with pytest.raises(GuardrailError, match="UNKNOWN_PLACEHOLDER"):
        check(c, a)


def test_synthetic_market_data_is_rejected_by_default():
    c, a = fixture()
    with pytest.raises(GuardrailError, match="FIXTURE_NOT_ALLOWED"):
        render(AnswerProposal.model_validate(a), EvidenceContext.model_validate(c))
