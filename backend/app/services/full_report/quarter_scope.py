"""Bounded quarter-report scope, never an assertion that the issuer has no risk.

Only a complete native source inventory can support a scope limitation. Any
positive topic anchor keeps that topic required. Annual reports get no waiver.
"""
from __future__ import annotations

import re
from app.services.full_report.source_quality import machine_ready
from typing import Any

from app.services.full_report.parser import digest

QUARTER_SCOPE_VERSION = "quarter-native-disclosure-boundaries-v1"
SEGMENT_REVENUE_ANCHOR = (r"(?:[\u4e00-\u9fffA-Za-z]{2,18}、){1,5}[\u4e00-\u9fffA-Za-z]{2,28}"
                          r"(?:年初至报告期末|报告期内|本期).{0,16}收入分别")
DETAIL_ANCHORS = {
    "M01.business": r"主营业务|经营模式|业务模式|收入来源|商业模式|" + SEGMENT_REVENUE_ANCHOR,
    "M01.products": r"主要产品|客户情况|业务分部|分部收入|产品结构|经营边界|" + SEGMENT_REVENUE_ANCHOR,
    "M04.constraints": r"受限资金|受限货币资金|资金受限|使用受限|资金约束|现金约束",
    "M06.commitments": r"担保|契约|承诺|授信",
    "M07.capitalization": r"资本化|开发支出",
    "M07.dividends": r"利润分配(?:预案|方案|计划)|现金分红(?:预案|方案|计划)|拟.{0,12}派发|不派发",
    "M09.policies": r"关键审计事项|会计政策变更|会计估计变更|持续经营重大|追溯调整",
}


def limitations(bundle: dict[str, Any]) -> dict[str, dict[str, Any]]:
    identity = bundle.get("identity", {})
    ledger, units = bundle.get("page_ledger", []), bundle.get("units", [])
    if (bundle.get("template") != "non_financial" or identity.get("report_type") not in {"q1", "q3"}
            or not ledger or [p.get("physical_page") for p in ledger] != list(range(1, len(ledger) + 1))
            or any(not machine_ready(p, bundle.get('binding',{}).get('pdf_sha256')) for p in ledger)):
        return {}
    spans = [s for unit in units for s in unit["segments"]]
    refs = {s["ref"] for s in spans}
    if refs != {r for p in ledger for r in p.get("refs", [])}:
        return {}
    text = "\n".join(re.sub(r"\s+", "", s["text"]) for s in spans)
    if not re.search(r"季度报告", text) or not re.search(r"季度财务报表", text):
        return {}
    # A full notes section would invalidate the short-quarter scope assumption.
    if re.search(r"(?:财务报表|合并财务报表|财务报告)附注", text):
        return {}
    cover_refs = [s["ref"] for s in spans if s["page"] == 1]
    proof = {"rule_version": QUARTER_SCOPE_VERSION, "pdf_sha256": bundle["binding"]["pdf_sha256"],
             "source_inventory_sha256": digest(ledger), "checked_pages": [p["physical_page"] for p in ledger],
             "evidence_refs": cover_refs, "status": "scope_limited",
             "reason": "当前季报的完整原件范围不足以支持该明细判断；不推断为零、不推断无风险，不外推年报附注。"}
    result = {topic_id: {**proof, "anchor_pattern": pattern}
              for topic_id, pattern in DETAIL_ANCHORS.items() if not re.search(pattern, text)}
    # A combined dividends/profit/interest cash-flow total cannot establish the
    # issuer's standalone actual dividend payment. Preserve this exact boundary.
    combined = [s["ref"] for s in spans if re.search(r"分配股利.{0,12}(?:利润|利息)", re.sub(r"\s+", "", s["text"]))]
    if combined and not re.search(r"(?:本期|报告期内).{0,12}(?:实际支付|已派发).{0,16}(?:现金红利|现金股利)", text):
        result["M07.dividend_payments"] = {**proof, "evidence_refs": combined,
            "reason": "原表存在股利、利润或利息的合并支付口径，不能据此核验本主体独立现金分红实付金额。"}
    return result
