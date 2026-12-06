"""Build complete, synthetic Context -> Output fixtures and checked rendering."""
import hashlib
import json
from pathlib import Path

from contracts import AnswerProposal, EvidenceContext
from guardrails import TEMPLATES, render

OUT = Path(__file__).resolve().parent.parent / "examples"
STAMP = "2026-11-24T08:10:00Z"


def evidence(key, subject, metric, value, unit, capability, predicate, kind="quant_fact", text=None, reason=None, window="close_fixture"):
    return {"evidence_id": key, "kind": kind, "subject_id": subject,
            "snapshot_id": "fixture_snapshot", "source_id": "synthetic_not_market_data",
            "source_entitlement": "admitted", "revision": 1,
            "source_digest": hashlib.sha256(key.encode()).hexdigest(),
            "time": {"trade_date": "2026-11-24", "market_timezone": "Asia/Shanghai",
                     "event_time": "2026-11-24T07:00:00Z", "source_published_at": "2026-11-24T07:30:00Z",
                     "fetched_at": "2026-11-24T07:40:00Z", "available_at": "2026-11-24T07:40:00Z",
                     "published_at": "2026-11-24T08:00:00Z", "validated_at": "2026-11-24T07:50:00Z"},
            "window_id": window, "metric_id": metric, "value": value, "unit": unit,
            "format_id": {"CNY": "cny_yuan_2", "ratio": "percent_2", "count": "integer", "multiple": "multiple_2", "text": "plain_text", "not_applicable": "na"}[unit],
            "text_value": text, "reason_code": reason, "required_capability": capability,
            "permitted_predicates": [predicate], "display_name": key,
            "methodology": {"factor_version": "fixture_quant_v1", "formula_id": metric,
                            "source_field": metric, "source_unit": unit,
                            "input_snapshot_ids": ["fixture_raw_snapshot"],
                            "window_start": None, "window_end": "2026-11-24",
                            "calendar_version": "fixture_calendar", "adjustment_basis": "not_applicable",
                            "adjustment_anchor": None, "sample_count": None}}


def contract(cid, subject, kind, pred, refs, placeholders, template, caps, conflict=None):
    return {"contract_id": cid, "task_id": "task_main", "subject_id": subject, "kind": kind,
            "predicate": pred, "allowed_evidence_refs": refs, "required_evidence_refs": refs,
            "required_placeholder_refs": placeholders, "allowed_template_ids": [template],
            "conflict_id": conflict, "required_capabilities": caps}


def base(context_id, intent, target, enabled, contracts, items, missing=None):
    is_stock = target["kind"] == "instrument"
    return {"schema_version": "evidence_context.v2", "context_id": context_id,
            "user_query": "东方国信最近怎么样，资金流入是不是说明业绩改善？" if is_stock else "行业呢（承接已确认的最近二十交易日表现排名）",
            "fixture_only": True,
            "owner_scope_hash": "synthetic_owner", "request_hash": "synthetic_request", "as_of": STAMP,
            "plan": {"schema_version": "intent_plan.v2", "decision": "execute",
                     "tasks": [{"task_id": "task_main", "intent": intent, "subtype": "overview" if is_stock else "rank",
                                "targets": [target], "horizon": {"basis": "trading_sessions", "count": 20, "start": "2026-10-27", "end": "2026-11-24"},
                                "metric_id": "return_20d" if not is_stock else None,
                                "top_k": 3 if not is_stock else None, "direction": "desc" if not is_stock else None,
                                "required_capabilities": enabled}],
                     "candidates": [], "active_symbol": target["id"] if is_stock else None,
                     "active_scope": "instrument" if is_stock else "industry", "context_revision": 2,
                     "decision_basis": "master_exact" if is_stock else "explicit_reference", "reason_codes": []},
            "coverage": {"eligible": 100, "valid": 100, "industry_target": 0 if is_stock else 31,
                         "industry_valid": 0 if is_stock else 9, "classification_version": "fixture_sw_level_one",
                         "universe_version": "fixture_universe", "calculation_method": "equal_weight_constituent_returns"},
            "enabled_capabilities": enabled, "evidence": items, "conflict_flag": False,
            "counter_evidence": [], "claim_contracts": contracts,
            "allowed_action_ids": ["view_evidence"], "missing_reason_codes": missing or [],
            "counter_search_status": "searched_no_qualified_counter"}


def proposal(context):
    blocks = []
    for permit in context["claim_contracts"]:
        blocks.append({"block_id": "block_" + permit["contract_id"], "contract_id": permit["contract_id"],
                       "task_id": permit["task_id"], "subject_id": permit["subject_id"], "kind": permit["kind"],
                       "predicate": permit["predicate"], "template_id": permit["allowed_template_ids"][0],
                       "text": TEMPLATES[permit["allowed_template_ids"][0]], "evidence_refs": permit["required_evidence_refs"],
                       "conflict_id": permit["conflict_id"], "required_capabilities": permit["required_capabilities"]})
    return {"schema_version": "assistant_answer.v2", "context_id": context["context_id"],
            "blocks": blocks, "missing_reason_codes": context["missing_reason_codes"], "action_ids": ["view_evidence"]}


def build():
    OUT.mkdir(exist_ok=True)
    stock = "CN/SZSE/300166"
    items = [evidence("close", stock, "nominal_close", "21.40", "CNY", "quotes", "quote_observation"),
             evidence("funds", stock, "large_order_net_active_5d_cny", "10000000", "CNY", "daily_factors", "fund_flow_observation", window="five_sessions_fixture"),
             evidence("profit", stock, "parent_net_profit", "-20000000", "CNY", "financial_factors", "flow_profit_tension", window="disclosed_quarter_fixture"),
             evidence("roe_missing", stock, "roe", None, "not_applicable", "financial_factors", "missing_roe", kind="missing", reason="source_field_unavailable"),
             evidence("pe_na", stock, "pe_ttm", None, "not_applicable", "financial_factors", "loss_pe_not_applicable", kind="missing", reason="negative_earnings")]
    permits = [contract("quote_contract", stock, "observation", "quote_observation", ["close"], ["close"], "quote", ["quotes"]),
               contract("fund_contract", stock, "observation", "fund_flow_observation", ["funds"], ["funds"], "fund_observation", ["daily_factors"]),
               contract("counter_contract", stock, "counter", "flow_profit_tension", ["funds", "profit"], ["profit"], "profit_counter", ["daily_factors", "financial_factors"], "flow_loss_conflict"),
               contract("roe_contract", stock, "limitation", "missing_roe", ["roe_missing"], [], "missing_roe", ["financial_factors"]),
               contract("pe_contract", stock, "limitation", "loss_pe_not_applicable", ["pe_na"], [], "loss_pe", ["financial_factors"])]
    first = base("diagnosis_fixture", "STOCK_DIAGNOSIS", {"kind": "instrument", "id": stock, "label": "东方国信"},
                 ["quotes", "daily_factors", "financial_factors"], permits, items, ["source_field_unavailable", "negative_earnings"])
    first["conflict_flag"] = True
    first["evidence"][1]["permitted_predicates"].append("flow_profit_tension")
    first["counter_search_status"] = "qualified_counter_found"
    first["counter_evidence"] = [{"conflict_id": "flow_loss_conflict", "rule_id": "flow_positive_profit_negative", "relation": "cross_dimension_tension",
                                  "subject_id": stock, "support_refs": ["funds"], "counter_refs": ["profit"], "confirmed_at": STAMP,
                                  "limitation_code": "different_horizons_not_causation"}]
    scope = "CN/SW_FIXTURE/L1/COVERED"
    items = [evidence("covered", scope, "industry_valid", "9", "count", "industry_ranking", "coverage_limit", "coverage"),
             evidence("target", scope, "industry_target", "31", "count", "industry_ranking", "coverage_limit", "coverage"),
             evidence("method", scope, None, None, "text", "industry_ranking", "ranking_method_limit", "coverage", text="同窗口等权样本表现")]
    permits = [contract("scope_contract", scope, "limitation", "coverage_limit", ["covered", "target"], ["covered", "target"], "scope", ["industry_ranking"])]
    for suffix, name, value in [("a", "电子", "0.081"), ("b", "机械设备", "0.057"), ("c", "基础化工", "0.042")]:
        items += [evidence("industry_" + suffix, scope, None, None, "text", "industry_ranking", "covered_rank", text=name),
                  evidence("return_" + suffix, scope, "return_20d", value, "ratio", "industry_ranking", "covered_rank", window="twenty_sessions_fixture")]
        permits.append(contract("rank_" + suffix + "_contract", scope, "observation", "covered_rank", ["industry_" + suffix, "return_" + suffix], ["industry_" + suffix, "return_" + suffix], "rank_" + suffix, ["industry_ranking"]))
    permits.append(contract("method_contract", scope, "limitation", "ranking_method_limit", ["method"], [], "rank_limitation", ["industry_ranking"]))
    second = base("industry_fixture", "RANKING_QUERY", {"kind": "industry", "id": scope, "label": "已覆盖申万一级行业样本"}, ["industry_ranking"], permits, items, ["partial_industry_scope"])
    # Fixture universe has 100 eligible members per covered industry, all valid.
    second["coverage"]["eligible"] = 900
    second["coverage"]["valid"] = 900
    for name, context in [("stock_conflict", first), ("industry_followup", second)]:
        answer = proposal(context)
        typed_context = EvidenceContext.model_validate(context)
        typed_answer = AnswerProposal.model_validate(answer)
        rendered = render(typed_answer, typed_context, allow_fixture_data=True)
        for filename, data in [("context", context), ("output", answer), ("rendered", rendered)]:
            (OUT / f"{name}.{filename}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    build()
