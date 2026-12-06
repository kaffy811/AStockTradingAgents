"""Conservative content prerequisites, independent of task and human approval.

Topic names are assigned by code, never accepted from model labels. A topical
quote plus a validated interpretation is necessary, not a proof of financial
truth. Model support review and professional sign-off remain separate gates.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.services.full_report.analysis_contracts import (
    APPLICABILITY_VERSION, CONTENT_VERSION, MODULE_IDS, TopicCoverage, without_fact_tokens,
)
from app.services.full_report.analysis_validation import VALIDATOR_VERSION, _COVERAGE_LIMIT
from app.services.full_report.parser import digest
from app.services.full_report.disclosure_scope import dividend_plan, dividend_payment, current_dividend_payment, invalid_payment_inference


@dataclass(frozen=True)
class Topic:
    module: str
    key: str
    label: str
    pattern: str
    numeric: str = ""


TOPICS = (
    Topic("M01", "business", "经营模式与收入来源", r"业务模式|收入来源|经营模式|商业模式|主营业务|收入分别|收入构成|业务范围|业务边界|经营构成|经营范围|业务板块"),
    Topic("M01", "products", "主要业务、产品或经营边界", r"产品|客户|业务分部|经营边界|业务边界|业务范围|收入分别|业务结构|业务板块|经营构成|经营范围"),
    Topic("M02", "revenue", "营业收入变化（不含营业总收入替代）", r"营业收入", "revenue_comparison"),
    Topic("M02", "total_revenue", "营业总收入（独立列示）", r"营业总收入", "total_revenue_comparison"),
    Topic("M02", "profit", "同口径利润变化", r"净利润|盈利变化", "profit_comparison"),
    Topic("M02", "drivers", "变化驱动及未证实原因", r"变动原因|增长原因|下降原因|驱动|影响因素|原因尚未证实|主要系|主要由于|所致|归因"),
    Topic("M03", "cash_profit", "利润与经营现金的关系及口径限制", r"利润|盈利|现金", "cash_profit"),
    Topic("M03", "estimates", "非经常项、减值或会计估计的影响", r"非经常|减值|会计估计|扣除非经常"),
    Topic("M04", "operating", "经营现金变化", r"经营活动|经营现金", "operating_cashflow_comparison"),
    Topic("M04", "investing", "投资现金变化", r"投资活动|投资现金", "investing_cashflow_comparison"),
    Topic("M04", "financing", "融资现金变化", r"筹资活动|融资现金|筹资现金", "financing_cashflow_comparison"),
    Topic("M04", "constraints", "现金使用与资金约束", r"受限|资金约束|现金约束|资金需求|流动性"),
    Topic("M05", "structure", "资产结构及变化", r"资产结构|应收|存货|贷款|金融资产|在建工程|固定资产|非流动资产"),
    Topic("M05", "recovery", "减值或回收风险", r"减值|回收|账龄|信用风险|不良贷款|拨备"),
    Topic("M06", "maturity", "债务期限与流动性", r"到期|期限|偿债|流动性|存款期限"),
    Topic("M06", "capital", "资本约束与承诺", r"资本|契约|承诺|担保|授信|股本|股东权益|所有者权益|库存股|专项储备"),
    Topic("M06", "commitments", "承诺、契约或担保", r"承诺|契约|担保|授信"),
    Topic("M07", "research", "研发费用与经营关系", r"研发费用|研发投入|研发支出"),
    Topic("M07", "capitalization", "研发资本化及影响", r"研发.{0,12}资本化|资本化.{0,12}研发"),
    Topic("M07", "investment", "资本投入及回报", r"资本开支|资本性支出|资本投入|购建|投资回报|资本配置"),
    Topic("M07", "dividends", "现金分红计划（非实付）", r"分红|股利|利润分配|现金红利"),
    Topic("M07", "dividend_payments", "现金分红实际支付（独立证据）", r"分红|股利|现金红利"),
    Topic("M08", "events", "重大事项、资本管理及所属期间", r"关联|重要事项|诉讼|担保|期后事项|治理|回购|库存股|股权激励|资本管理"),
    Topic("M09", "audit", "审计意见及适用边界", r"审计意见|审计报告|未经审计|审阅报告"),
    Topic("M09", "policies", "关键审计事项、会计政策或估计影响", r"关键审计事项|会计政策|会计估计|追溯调整|重列|重分类|会计准则|持续经营(?:重大|风险|不确定)"),
)
_RELATION = re.compile(r"影响|由于|因此|意味着|支持|取决|约束|风险|形成|可能|不能|匹配|反映|对应|尚未证实|主要系|变动原因|归因|所致|相一致|表明|构成|体现|等额划转|互相抵消|推动|驱动|对冲|主导|不代表|(?:综合|结合).{0,80}判断|提示.{0,80}(?:核验|局限|保证)")
SYNTHESIS_MODULES = {'operations': {'M01', 'M02'}, 'profit_quality': {'M02', 'M03', 'M05'},
                     'cash_capital': {'M04', 'M06', 'M07'}, 'material_risks': {'M05', 'M08', 'M09'}}


def synthesis_module_requirements(bundle: dict[str, Any]) -> dict[str, set[str]]:
    from app.services.full_report.quarter_scope import limitations
    scope = limitations(bundle)
    groups = {k: set(v) for k, v in SYNTHESIS_MODULES.items()}
    if scope and all(f'{t.module}.{t.key}' in scope for t in TOPICS if t.module == 'M01'):
        groups['operations'] = {'M02', 'M04'}
    return groups


def checked(claim: dict[str, Any], bundle: dict[str, Any]) -> bool:
    validation = claim.get("validation", {})
    evidence = claim.get("evidence", [])
    return bool(claim.get("claim_id") and evidence and all(
        e.get("pdf_sha256") == bundle["binding"].get("pdf_sha256") for e in evidence)
        and validation.get("validator_version") == VALIDATOR_VERSION
        and validation.get("references") == "passed"
        and validation.get("numbers") == "bound_to_machine_verified_facts"
        and validation.get("semantic_support") == "model_checked_not_human_approved"
        and claim.get("support_review", {}).get("supported") is True)


def interpretation(claim: dict[str, Any]) -> bool:
    if (claim.get("validation", {}).get("limitations_policy") == "coverage_pending"
            or claim.get("limitations", "").strip() == _COVERAGE_LIMIT):
        return False
    return (claim.get("kind") in {"judgment", "issuer_explanation", "hypothesis"}
            and len(claim.get("reasoning", "").strip()) >= 8
            and bool(_RELATION.search(claim.get("reasoning", "")))
            and len(claim.get("limitations", "").strip()) >= 8
            and (bool(claim.get("validation", {}).get("limitation_scope_proof"))
                 or bool(claim.get("evidence_boundary") and claim.get("validation", {}).get("limitations_policy") == "source_bound")
                 or bool(re.search(r"若.{4}|但.{4}|不能.{4}|不代表.{4}|尚需.{4}|尚未.{4}|取决于.{4}|口径不同|无法.{4}|不影响.{4}|不足以.{4}", claim.get("limitations", "")))))


def same_basis(left: dict[str, Any], right: dict[str, Any]) -> bool:
    keys = ("ts_code", "scope", "currency", "unit", "basis")
    return (left.get("currency") is not None and all(left.get(k) == right.get(k) for k in keys)
            and {(e.get("report_id"), e.get("pdf_sha256")) for e in left.get("evidence", [])}
            == {(e.get("report_id"), e.get("pdf_sha256")) for e in right.get("evidence", [])})


def comparable(left: dict[str, Any], right: dict[str, Any], period: str | None) -> bool:
    try:
        current, previous = date.fromisoformat(left["period_end"]), date.fromisoformat(right["period_end"])
        start, old_start = date.fromisoformat(left["period_start"]), date.fromisoformat(right["period_start"])
        return (same_basis(left, right) and left["metric"] == right["metric"]
                and left["period_end"] == period and current.year == previous.year + 1
                and (current.month, current.day) == (previous.month, previous.day)
                and start.year == old_start.year + 1 and (start.month, start.day) == (old_start.month, old_start.day))
    except (KeyError, TypeError, ValueError):
        return False


def numeric_support(topic: Topic, claim: dict[str, Any], bundle: dict[str, Any]) -> bool:
    facts = [bundle["facts"][fid] for fid in claim.get("fact_ids", []) if fid in bundle["facts"]]
    if topic.numeric == "cash_profit":
        for cash in facts:
            for profit in facts:
                if (cash["metric"] == "operating_cashflow" and profit["metric"] in {"net_profit", "parent_net_profit"}
                        and same_basis(cash, profit) and cash.get("scope") == "consolidated"
                        and cash.get("period_end") == bundle["identity"].get("period_end")
                        and (cash.get("period_start"), cash.get("period_end")) == (profit.get("period_start"), profit.get("period_end"))):
                    text = claim.get("reasoning", "") + claim.get("limitations", "")
                    if profit["metric"] != "parent_net_profit" or all(s in text for s in ("归母", "合并", "口径")):
                        return claim.get("kind") == "judgment"
        return False
    metrics = {"revenue_comparison": {"revenue"}, "total_revenue_comparison": {"total_revenue"},
               "profit_comparison": {"net_profit", "parent_net_profit"}}.get(
                   topic.numeric, {topic.numeric.removesuffix("_comparison")})
    return any(a["metric"] in metrics and comparable(a, b, bundle["identity"].get("period_end"))
               for a in facts for b in facts)


def audit_scope_boundary(topic: Topic, claim: dict[str, Any]) -> bool:
    if topic.module != "M09" or topic.key != "audit":
        return False
    # A specific assurance limit can be in the reasoning itself. A generic
    # replaced limitation alone never establishes this exception.
    prose = claim.get("text", "") + claim.get("reasoning", "")
    if claim.get("validation", {}).get("limitations_policy") != "coverage_pending":
        prose += claim.get("limitations", "")
    quotes = " ".join(e.get("quote", "") for e in claim.get("evidence", []))
    return bool(re.search(r"未经审计|审计状态|审计意见", prose)
                and re.search(r"审计|审阅", quotes)
                and re.search(r"(?:审计|审阅).{0,35}(?:保证|调整|风险)|不能.{0,35}(?:审计意见|标准无保留|完全未经核查)|未经审计不等于", prose))


def reported_accounting_comparison(topic: Topic, claim: dict[str, Any], bundle: dict[str, Any]) -> bool:
    """Only the independent total-income comparison, never a general analysis waiver."""
    if (topic.module != 'M02' or topic.key != 'total_revenue' or claim.get('kind') != 'reported'
            or claim.get('validation', {}).get('limitations_policy') == 'coverage_pending'
            or not numeric_support(topic, claim, bundle)):
        return False
    explanation = without_fact_tokens(claim.get('text', '') + claim.get('reasoning', ''))
    quotes = ' '.join(e.get('quote', '') for e in claim.get('evidence', []))
    boundary = claim.get('limitations', '')
    return bool('营业总收入' in quotes and '营业收入' in quotes
                and re.search(r'利息收入|手续费|佣金', quotes)
                and re.search(r'独立列示|分列|不能.{0,16}替代|不可.{0,12}互代', explanation)
                and '营业总收入' in explanation and '营业收入' in explanation
                and re.search(r'利息|手续费|佣金', explanation)
                and re.search(r'不能.{0,20}(?:原因|因果|替代|互代)', boundary))


def topical(topic: Topic, claim: dict[str, Any], bundle: dict[str, Any]) -> bool:
    audit_boundary = audit_scope_boundary(topic, claim)
    accounting_comparison = reported_accounting_comparison(topic, claim, bundle)
    if not checked(claim, bundle) or not (interpretation(claim) or audit_boundary or accounting_comparison):
        return False
    if not profit_analysis_kind(topic, claim):
        return False
    if not any(t.get("topic_id") == f"{topic.module}.{topic.key}" and t.get("supported") is True
               for t in claim.get("support_review", {}).get("topic_support", [])):
        return False
    prose = without_fact_tokens(claim.get("text", "") + claim.get("reasoning", ""))
    quotes = " ".join(re.sub(r'\s+', '', e.get("quote", "")) for e in claim["evidence"])
    if not re.search(topic.pattern, prose) or not re.search(topic.pattern, quotes):
        return False
    if topic.key == "dividends":
        # A proposal cannot stand in for cash paid. Both states must be discussed
        # and located, or this topic remains a gap rather than guessing payment.
        if not dividend_plan(prose) or not dividend_plan(quotes) or invalid_payment_inference(prose, quotes):
            return False
    if topic.key == "dividend_payments" and (not dividend_payment(prose) or not current_dividend_payment(quotes)):
        return False
    if topic.key == "dividends" and re.search(r"当期|本期|报告期|半年度", prose):
        year = str(bundle['identity'].get('report_year') or str(bundle['identity'].get('period_end', ''))[:4])
        if re.search(r"上年|以前年度|前期", quotes) or any(y != year for y in re.findall(r"20\d{2}", quotes)):
            return False
    if topic.module == "M07" and topic.key not in {"dividends", "dividend_payments"} and not all(
            re.search(r"现金|利润|收入|回报|经营|产能", text) for text in (prose, quotes)):
        return False
    if topic.module == "M08" and not event_period_bound(claim):
        return False
    return not topic.numeric or numeric_support(topic, claim, bundle)


def profit_analysis_kind(topic: Topic, claim: dict[str, Any]) -> bool:
    """Direct issuer explanations of losses retain their disclosure identity."""
    if topic.module != 'M03' or claim.get('kind') == 'judgment':
        return True
    if topic.key != 'estimates' or claim.get('kind') != 'issuer_explanation':
        return False
    quotes = ' '.join(e.get('quote', '') for e in claim.get('evidence', []))
    prose = claim.get('text', '') + claim.get('reasoning', '')
    return bool(re.search(r'减值|会计估计', quotes)
                and re.search(r'主要系|主要由于|所致|变动原因', quotes)
                and re.search(r'减值|会计估计', prose)
                and re.search(r'影响|抵减|计入|营业利润|当期损益', prose))


def event_period_bound(claim: dict[str, Any]) -> bool:
    """The period may be in the already located original event disclosure."""
    prose = claim.get('text', '') + claim.get('reasoning', '')
    quotes = ' '.join(e.get('quote', '') for e in claim.get('evidence', []))
    return bool(re.search(r'报告期|期后|本期|当期', prose + quotes))


def source_signature(claim: dict[str, Any], bundle: dict[str, Any]) -> str:
    facts = [bundle["facts"][fid] for fid in claim.get("fact_ids", []) if fid in bundle["facts"]]
    if facts:
        # Different fact IDs/rows for the same economic measure are candidates,
        # not distinct economic support for a cross-chapter conclusion.
        keys = ("ts_code", "metric", "scope", "currency", "unit", "basis", "period_start", "period_end")
        return digest(sorted({digest({**{k: f.get(k) for k in keys},
                                      "revisions": sorted({(e.get("report_id"), e.get("pdf_sha256"))
                                                           for e in f.get("evidence", [])})}) for f in facts}))
    return digest(sorted({(e.get('pdf_sha256'), e.get('page')) for e in claim.get('evidence', [])}))


def topic_diagnostics(topic: Topic, claim: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
    """Explain eligibility without changing a claim, kind, or acceptance result."""
    prose = without_fact_tokens(claim.get('text', '') + claim.get('reasoning', ''))
    quotes = ' '.join(re.sub(r'\s+', '', e.get('quote', '')) for e in claim.get('evidence', []))
    checks = {
        'checked': checked(claim, bundle),
        'interpretation_or_audit_boundary': (interpretation(claim) or audit_scope_boundary(topic, claim)
                                             or reported_accounting_comparison(topic, claim, bundle)),
        'model_topic_support': any(t.get('topic_id') == f'{topic.module}.{topic.key}' and t.get('supported') is True
                                   for t in claim.get('support_review', {}).get('topic_support', [])),
        'prose_subject': bool(re.search(topic.pattern, prose)),
        'original_subject': bool(re.search(topic.pattern, quotes)),
        'numeric_binding': not topic.numeric or numeric_support(topic, claim, bundle),
        'profit_analysis_kind': profit_analysis_kind(topic, claim),
        'event_period_bound': topic.module != 'M08' or event_period_bound(claim),
    }
    return {'claim_id': claim.get('claim_id'), 'checks': checks,
            'failed_components': [key for key, value in checks.items() if not value],
            'accepted': topical(topic, claim, bundle),
            'limitation_scope': claim.get('validation', {}).get('limitations_policy')}


def content_assessment(bundle: dict[str, Any], chapters: list[dict[str, Any]], synthesis: dict[str, Any]) -> dict[str, Any]:
    from app.services.full_report.quarter_scope import limitations
    scope_limits = limitations(bundle)
    rows = []
    for topic in TOPICS:
        exemption = (bundle["template"] == "bank" and topic.module == "M07" and topic.key in {"research", "capitalization"}
                     and bool(bundle.get("template_release_id"))
                     and "bank_capital_allocation" in bundle.get("requirements", {}).get("M07", [])
                     and "research_capitalization" not in bundle.get("requirements", {}).get("M07", []))
        claims = [c for chapter in chapters if chapter["module"] == topic.module for c in chapter["claims"]]
        # Banks use funding/profit notes, not an industrial cash-conversion score.
        effective = topic
        if bundle["template"] == "bank" and topic.key == "cash_profit":
            effective = Topic("M03", "cash_profit", "银行盈利、资金与信用成本的关系", r"净利息|信用成本|拨备|利息净收入")
        selected = ([c for c in claims if topical(effective, c, bundle)]
                    if not exemption and bundle["template"] in {"bank", "non_financial"} else [])
        limited = scope_limits.get(f"{topic.module}.{topic.key}") if not selected else None
        rows.append(TopicCoverage(
            topic_id=f"{topic.module}.{topic.key}", module=topic.module, label=effective.label,
            status="not_applicable" if exemption else "supported" if selected else "scope_limited" if limited else "evidence_gap", claim_ids=sorted({c["claim_id"] for c in selected}),
            fact_ids=sorted({fid for c in selected for fid in c.get("fact_ids", [])}),
            evidence_refs=([f"template:{digest(bundle['requirements'])}"] if exemption else limited['evidence_refs'] if limited else
                           sorted({e["ref"] for c in selected for e in c["evidence"]})),
            reason_code="FORMAL_BANK_TEMPLATE_EXEMPTION" if exemption else "VALIDATED_TOPICAL_INTERPRETATION" if selected else "BOUND_QUARTER_DISCLOSURE_SCOPE" if limited else "TOPICAL_EVIDENCE_OR_INTERPRETATION_MISSING",
            applicability_rule_version=APPLICABILITY_VERSION,
            applicability_basis=(f"bank:formal_release:{bundle['template_release_id']}:bank_capital_allocation" if exemption
                                 else f"{limited['rule_version']}:{limited['source_inventory_sha256']}:{limited['reason']}" if limited
                                 else f"{bundle['template']}:required;no_model_supplied_exemption"),
        ).model_dump(mode="json"))
    by_id = {c["claim_id"]: (chapter["module"], c) for chapter in chapters for c in chapter["claims"]}
    group_modules = synthesis_module_requirements(bundle)
    groups = []
    for group, modules in group_modules.items():
        claim = synthesis.get("groups", {}).get(group, {})
        deps = {cid: by_id[cid] for cid in claim.get("depends_on", []) if cid in by_id}
        topical_ids = {cid for row in rows if row["module"] in modules for cid in row["claim_ids"]}
        relevant = {cid: value for cid, value in deps.items() if cid in topical_ids}
        # Duplicated statements under different chapter IDs are one source.
        signatures = {source_signature(c, bundle) for _, c in relevant.values()}
        valid = (checked(claim, bundle) and interpretation(claim)
                 and len({m for m, _ in relevant.values()}) >= 2 and len(signatures) >= 2)
        groups.append({"group": group, "status": "supported" if valid else "evidence_gap",
                       "claim_ids": [claim["claim_id"]] if valid else [],
                       "reason_code": "DISTINCT_TOPICAL_DEPENDENCIES" if valid else "DISTINCT_TOPICAL_SYNTHESIS_MISSING"})
    gaps = [{"topic_id": r["topic_id"], "label": r["label"], "reason_code": r["reason_code"]}
            for r in rows if r["status"] == "evidence_gap"]
    gaps += [{"topic_id": "M10." + g["group"], "reason_code": g["reason_code"]}
             for g in groups if g["status"] != "supported"]
    present = {c["module"] for c in chapters if c["claims"]}
    fully_limited = {m for m in MODULE_IDS if all(r['status'] == 'scope_limited' for r in rows if r['module'] == m)}
    if set(MODULE_IDS) - present - fully_limited:
        gaps.append({"topic_id": "chapters", "reason_code": "REQUIRED_CHAPTER_MISSING"})
    if bundle.get("conflicts"):
        gaps.append({"topic_id": "financial_alignment", "reason_code": "UNRESOLVED_FACT_CONFLICTS"})
    from app.services.full_report.source_quality import machine_ready
    if any(not machine_ready(p, bundle.get('binding',{}).get('pdf_sha256')) for p in bundle.get('page_ledger', [])):
        gaps.append({'topic_id':'source_pages','reason_code':'SOURCE_PAGE_QUALITY_UNRESOLVED'})
    return {"content_contract_version": CONTENT_VERSION, "content_readiness": "partial" if gaps else "ready",
            "topic_coverage": rows, "synthesis_coverage": groups, "content_gaps": gaps,
            "topic_diagnostics": [{"topic_id": f'{topic.module}.{topic.key}',
                "claims": [topic_diagnostics(topic, claim, bundle)
                           for chapter in chapters if chapter['module'] == topic.module for claim in chapter['claims']]}
                for topic in TOPICS],
            "scope_limitations": scope_limits,
            "review_boundary": "necessary_content_checks_only_not_professional_approval"}
