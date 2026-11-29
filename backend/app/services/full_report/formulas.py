"""Allowlisted arithmetic over verified financial cells, with operand provenance."""
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta

from app.services.full_report.parser import digest
from app.services.report_derived_fact_service import net_margin_percentage, subtract_cumulative_cashflow
from app.services.report_fact_publication import ReportFact

FORMULA_VERSION = "full-report-formulas-v4-explicit-profit-attribution"


def calculate(formula_id: str, operands: tuple[ReportFact, ReportFact], *, template: str) -> dict:
    left, right = operands
    if template not in {"non_financial", "bank"}:
        raise ValueError("FORMULA_NOT_APPLICABLE")
    if any(fact.unit != "CNY" or fact.currency != "CNY" or fact.scope != "consolidated" for fact in operands):
        raise ValueError("FORMULA_SCOPE_OR_UNIT_MISMATCH")
    revisions = {(row.report_id, row.pdf_sha256) for fact in operands for row in fact.evidence}
    if left.ts_code != right.ts_code or len(revisions) != 1 or any(fact.operation != "reported" for fact in operands):
        raise ValueError("FORMULA_REVISION_MISMATCH")
    if formula_id == "cumulative_cashflow_difference":
        if not (
            left.metric == right.metric == "operating_cashflow"
            and left.basis == right.basis == "cumulative"
            and left.period_start == right.period_start
            and left.period_start is not None
            and left.period_start == date(left.period_end.year, 1, 1)
            and left.period_start.year == left.period_end.year == right.period_end.year
            and (right.period_end.month, left.period_end.month) in {(3, 6), (6, 9), (9, 12)}
            and (right.period_end.month, right.period_end.day) in {(3, 31), (6, 30), (9, 30)}
            and (left.period_end.month, left.period_end.day) in {(6, 30), (9, 30), (12, 31)}
        ):
            raise ValueError("FORMULA_PERIOD_MISMATCH")
        value = subtract_cumulative_cashflow(left.value, right.value)
        unit = "CNY"
    elif formula_id == "year_on_year_change":
        if (left.metric != right.metric or left.metric not in {"revenue", "total_revenue", "net_profit", "parent_net_profit"}
                or left.basis != right.basis or left.period_start is None or right.period_start is None
                or left.period_end.year != right.period_end.year + 1
                or (left.period_end.month, left.period_end.day) != (right.period_end.month, right.period_end.day)
                or left.period_start.year != right.period_start.year + 1
                or (left.period_start.month, left.period_start.day) != (right.period_start.month, right.period_start.day)):
            raise ValueError("FORMULA_PERIOD_MISMATCH")
        if right.value <= 0:
            raise ValueError("FORMULA_NONPOSITIVE_DENOMINATOR")
        value, unit = (left.value - right.value) / right.value * Decimal(100), "percent"
    elif formula_id in {"parent_profit_margin", "operating_cash_conversion", "consolidated_operating_cash_conversion"}:
        expected = {"parent_profit_margin": ("parent_net_profit", "revenue"),
                    "operating_cash_conversion": ("operating_cashflow", "parent_net_profit"),
                    "consolidated_operating_cash_conversion": ("operating_cashflow", "net_profit")}[formula_id]
        if template != "non_financial" or (left.metric, right.metric) != expected:
            raise ValueError("FORMULA_NOT_APPLICABLE")
        if (left.period_start, left.period_end, left.basis) != (right.period_start, right.period_end, right.basis):
            raise ValueError("FORMULA_PERIOD_MISMATCH")
        if right.value <= 0:
            raise ValueError("FORMULA_NONPOSITIVE_DENOMINATOR")
        value = net_margin_percentage(left.value, right.value) if formula_id == "parent_profit_margin" else left.value / right.value
        unit = "percent" if formula_id == "parent_profit_margin" else "ratio"
    else:
        raise ValueError("FORMULA_UNSUPPORTED")
    result = {"formula_id": formula_id, "formula_version": FORMULA_VERSION,
              "operand_fact_ids": [fact.fact_id for fact in operands],
              "value_decimal": format(value if unit == "CNY" else value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), "f"),
              "unit": unit, "rounding_policy": "exact_subtraction" if unit == "CNY" else "ROUND_HALF_UP_6DP",
              "ts_code": left.ts_code, "scope": left.scope,
              "period_start": (right.period_end + timedelta(days=1)).isoformat() if unit == "CNY" else str(left.period_start),
              "period_end": left.period_end.isoformat(),
              "period_basis": "single_quarter" if unit == "CNY" else left.basis,
              "checks": ["same_security", "same_revision", "matching_currency_scope", "compatible_periods"],
              "evidence_ids": sorted({row.evidence_id for fact in operands for row in fact.evidence})}
    definitions = {
        "parent_profit_margin": ("归母净利润/营业收入", "归母净利润占营业收入的比例，不是合并净利润率。"),
        "operating_cash_conversion": ("合并经营现金流/归母净利润", "现金流为合并范围，利润仅归属于母公司；此比率不是经营现金流/合并净利润，不能据此单独判断利润现金保障。"),
        "consolidated_operating_cash_conversion": ("合并经营现金流/合并净利润", "两项均为合并范围；比率仍受非现金项目及营运资金时点影响，不能替代盈利质量判断。"),
    }
    if formula_id in definitions:
        label, limitation = definitions[formula_id]
        result["ratio_definition"] = {"label": label, "numerator_metric": left.metric,
            "denominator_metric": right.metric, "numerator_statement_scope": left.scope,
            "denominator_statement_scope": right.scope,
            "denominator_profit_attribution": "parent_shareholders" if right.metric == "parent_net_profit" else "consolidated_total",
            "interpretation_limit": limitation}
    return {"calculation_id": digest(result), **result}
