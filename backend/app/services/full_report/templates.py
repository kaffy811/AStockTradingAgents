"""Draft G0 requirements. Financial review publishes templates in a later milestone."""
from dataclasses import dataclass

TEMPLATE_VERSION = "full-report-requirements-v2-separate-income-draft"


@dataclass(frozen=True)
class ModuleDefinition:
    module_id: str
    name: str
    requirements: tuple[str, ...]


MODULES = (
    ModuleDefinition("M01", "公司与业务", ("business_model", "segments", "revenue_policy")),
    ModuleDefinition("M02", "经营变化", ("income_statement_separate_revenue_rows", "comparable_revenue_profit", "costs_impairment", "issuer_drivers")),
    ModuleDefinition("M03", "盈利质量", ("nonrecurring_items", "estimates_policies", "profit_notes")),
    ModuleDefinition("M04", "现金流与利润匹配", ("cashflow_statement", "cashflow_components", "profit_reconciliation", "restricted_cash")),
    ModuleDefinition("M05", "资产与营运质量", ("balance_sheet", "receivables_ageing", "inventories", "goodwill_investments")),
    ModuleDefinition("M06", "负债与资本", ("interest_bearing_debt", "maturities_covenants", "liquidity")),
    ModuleDefinition("M07", "投入与回报", ("research_capitalization", "capital_expenditure", "dividends")),
    ModuleDefinition("M08", "治理与重大事项", ("related_parties", "guarantees_litigation", "subsequent_events")),
    ModuleDefinition("M09", "审计与会计政策", ("audit_status", "key_audit_going_concern", "restatements")),
    ModuleDefinition("M10", "跨章节综合", ("operations", "profit_quality", "cash_capital", "material_risks")),
)
_BANK_OVERRIDES = {
    "M01": ("bank_business_model", "income_components", "revenue_policy"),
    "M04": ("cashflow_statement", "bank_funding_flows", "deposit_lending_changes", "restricted_cash"),
    "M05": ("balance_sheet", "nonperforming_loans", "provision_coverage", "credit_concentration"),
    "M06": ("capital_adequacy", "liquidity_regulatory_basis", "funding_maturities"),
}


def module_requirements(template: str) -> dict[str, tuple[str, ...]]:
    if template not in {"non_financial", "bank"}:
        raise ValueError("TEMPLATE_UNSUPPORTED")
    return {
        module.module_id: _BANK_OVERRIDES.get(module.module_id, module.requirements)
        if template == "bank" else module.requirements
        for module in MODULES
    }
