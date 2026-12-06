"""Code-rendered inference limits bound to citations, never report-wide absence."""
from __future__ import annotations

import re
from typing import Any

from app.services.full_report.analysis_contracts import DraftClaim

BOUNDARIES = {
    "business_mix_not_profit": (r"收入|业务|产品", "本次推断仅以所引业务或收入材料的明示范围为限；不能将收入规模直接等同于各业务的盈利贡献或持续回报。"),
    "comparison_not_cause": (r"", "本次所引同口径财务比较仅证明已披露的变动；不能单凭数值变动认定具体业务原因。"),
    "cash_profit_not_cash_quality": (r"现金流|净利润", "本次所引经营现金与利润对应已披露期间和各自归属口径；不能单凭比值保证持续回款或未来现金质量。"),
    "cash_net_not_cash_use": (r"(?:经营|投资|筹资)活动产生的现金流量净额", "本次推断仅适用于所引现金流量净额口径；不能仅由净额推断全部资金用途或管理层动机。"),
    "carrying_value_not_recoverability": (r"资产|存货|应收|减值|坏账", "本次推断仅以所引资产或减值材料的明示范围为限；不能将账面金额或定性说明等同于可回收金额及后续信用损失。"),
    "expense_not_return": (r"研发费用|研发投入|研发支出|购建|投资支付", "本次推断仅限于所引研发或投资材料的明示范围；不能将费用、支出与预算口径互代，也不能由金额本身推断项目回报或资本化比例。"),
    "debt_balance_not_intent": (r"借款|负债|筹资|权益|库存股", "本次所引负债、融资或权益金额对应已披露时点与期间；不能单凭余额或净额认定主动去杠杆意图及未来偿债安全。"),
    "event_not_outcome": (r"股东|关联|诉讼|重要事项|重大事项|担保", "本次所引治理或重大事项仅对应其披露范围和期间；不能据此排除其他事项风险或保证后续经营结果。"),
    "audit_not_assurance": (r"审计|审阅", "本次推断仅以引文实际载明的审计或审阅状态为限；不能将未审计推为未经其他鉴证，也不能保证后续审计不发生调整。"),
    "original_explanation_not_quantification": (r"主要系|主要由于|原因|所致", "本次推断仅限于引文实际给出的原因与条件；不能把问项标题当作原因解释，也不能由定性叙述量化独立贡献或排除其他影响因素。"),
    "cross_chapter_not_forecast": (r"收入|利润|现金|资产|负债|研发|审计|股东", "本次所引跨章节经营与财务依据对应已披露期间；不能据此保证后续趋势或排除未经证实的竞争解释。"),
}


def scoped_explanation_boundary(text: str, citations: list[Any], refs: dict[str, Any]) -> dict[str, Any] | None:
    """Recognize a closed citation boundary, never infer report-wide absence.

    Legacy wording is only admitted for an explicit issuer-explanation row and
    matched detail category. Other non-disclosure assertions retain literal
    report-statement verification. This proof is saved alongside the claim.
    """
    from app.services.full_report.analysis_validation import _ABSENCE, locate_quote
    if re.search(r'全文|整份|整本|全报告|所有报告|全部报告|从未|从来|均未|一概|始终'
                 r'|(?:公司|季报|报告)(?:中|内|正文)?(?:未|没有|缺少|缺乏)', text):
        return None
    clauses = [s for s in re.split(r'[。；;]', text) if _ABSENCE.search(s)]
    if not clauses:
        return None
    proofs = []
    for clause in clauses:
        if re.search(r'(?:全文|整份|整本|全报告|公司|季报|报告)(?:中|内|正文)?(?:未|没有|缺少)', clause):
            return None
        explicit_row = re.search(r'原件本行|该引用行|本引用行|本次所引行', clause)
        bounded_explanation = re.search(r'(?:披露的|所引的?|该)变动原因.{0,24}(?:定性|简要)说明', clause)
        if not explicit_row and not bounded_explanation:
            return None
        if re.search(r'库龄|账龄|可收回金额|计提.*(?:测算|假设|比例)', clause):
            category, subject = 'recovery_detail', r'资产减值损失|信用减值损失|存货跌价|坏账损失'
        elif re.search(r'借款品种|利率|偿还批次|债务.*明细', clause):
            category, subject = 'debt_detail', r'偿还借款|偿还债务'
        else:
            return None
        matching = [c.ref for c in citations if c.ref in refs
                    and locate_quote(refs[c.ref]['text'], c.quote)
                    and re.search(subject, c.quote) and re.search(r'主要系|所致|归因', c.quote)]
        details = [word for word in ('库龄', '账龄', '可收回金额', '借款品种', '利率', '偿还批次') if word in clause]
        if not details or any(word in c.quote for c in citations if c.ref in matching for word in details):
            return None
        if not matching:
            return None
        proofs.append({'scope': 'cited_issuer_explanation_only', 'category': category,
                       'source_refs': sorted(set(matching))})
    return {'checks': proofs, 'does_not_establish_report_wide_absence': True}


def render_boundary(draft: DraftClaim, bundle: dict[str, Any]) -> tuple[str | None, str | None]:
    boundary = draft.evidence_boundary
    if boundary is None:
        return None, None
    refs = {s["ref"]: s for u in bundle["units"] for s in u["segments"]}
    selected = set(boundary.source_refs)
    if (len(selected) != len(boundary.source_refs) or not selected <= {c.ref for c in draft.citations}
            or not selected <= refs.keys()):
        return None, "INFERENCE_BOUNDARY_SOURCE_NOT_CITED"
    quotes = " ".join(c.quote for c in draft.citations if c.ref in selected)
    subject, text = BOUNDARIES[boundary.target]
    if not re.search(subject, re.sub(r"\s+", "", quotes)):
        return None, "INFERENCE_BOUNDARY_SUBJECT_MISMATCH"
    facts = [bundle["facts"][fid] for fid in draft.fact_ids if fid in bundle["facts"]]
    if boundary.target == "comparison_not_cause":
        from datetime import date
        from app.services.full_report.content_readiness import comparable, same_basis
        from app.services.full_report.analysis_validation import _METRIC_ALIASES
        current = bundle['identity'].get('period_end')
        matched = []
        for a in facts:
            for b in facts:
                flow = comparable(a, b, current)
                point = (a.get('basis') == 'point_in_time' and same_basis(a, b)
                         and a['metric'] == b['metric'] and a.get('period_end') == current
                         and b.get('period_end') == date(date.fromisoformat(current).year - 1, 12, 31).isoformat()) if current else False
                if flow or point:
                    matched.append(a)
        if not matched:
            return None, "INFERENCE_BOUNDARY_COMPARISON_NOT_BOUND"
        quoted = re.sub(r'\s+', '', quotes)
        def matches_metric(fact: dict[str, Any]) -> bool:
            candidate = quoted
            if fact['metric'] == 'net_profit':
                candidate = re.sub(_METRIC_ALIASES['parent_net_profit'], '', candidate)
            aliases = _METRIC_ALIASES.get(fact['metric'])
            labels = [bundle.get('fact_provenance', {}).get(e.get('evidence_id'), {}).get('raw_label', '')
                      for e in fact.get('evidence', [])]
            return bool((aliases and re.search(aliases, candidate)) or any(
                label and re.sub(r'\s+', '', label) in candidate for label in labels))
        if not any(matches_metric(fact) for fact in matched):
            return None, 'INFERENCE_BOUNDARY_COMPARISON_QUOTED_METRIC_MISMATCH'
    if boundary.target == "cash_profit_not_cash_quality":
        metrics = {f["metric"] for f in facts}
        if "operating_cashflow" not in metrics or not metrics & {"net_profit", "parent_net_profit"}:
            return None, "INFERENCE_BOUNDARY_CASH_PROFIT_NOT_BOUND"
    if boundary.target == "cross_chapter_not_forecast" and len(set(draft.depends_on)) < 2:
        return None, "INFERENCE_BOUNDARY_CROSS_SUPPORT_MISSING"
    return text, None
