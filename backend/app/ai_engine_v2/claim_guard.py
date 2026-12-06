"""Fail-closed reference validator/renderer; not connected to the production Chat path.

P0 strict prose uses registered templates. Free prose needs a separate assessed
profile: syntactic citation checks alone cannot prove factual entailment.
"""
from __future__ import annotations

import re
import json
import unicodedata
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

from .claims import AnswerProposal, EvidenceContext
from .point_in_time import FactTimeError, validate_fact_time

PLACEHOLDER = re.compile(r"\{\{ref:([a-z][a-z0-9_]{0,63})\}\}")
HAN_NUMERALS = set("零〇一二三四五六七八九十百千万亿兆两壹贰叁肆伍陆柒捌玖拾佰仟萬億")
UNIT_FORMAT = {"CNY": "cny_yuan_2", "ratio": "percent_2", "count": "integer", "multiple": "multiple_2", "text": "plain_text", "not_applicable": "na"}

# These are examples of a versioned, server-reviewed template catalog.
TEMPLATES = {
    "quote": "已核对报价为{{ref:close}}；其时点与适用范围以证据卡为准。",
    "archived_close": "收盘记录中的名义收盘价为{{ref:close}}。该记录仅适用于证据列示的交易日；来源时点未核实，不能用作当前实时价格。",
    "fund_observation": "近期大单口径净主动额为{{ref:funds}}，反映该口径下的交易流向，不能据此识别机构身份。",
    "profit_counter": "已披露报告期归母净利润为{{ref:profit}}。交易流向偏强与报告期亏损并存，不能据此推导盈利改善；相关指标观察窗口不同。",
    "missing_roe": "净资产收益率资料暂缺，相关盈利质量判断保留，不用空值代替正常水平。",
    "loss_pe": "亏损状态下市盈率不适合用于便宜程度排序，不能把空值当成低估。",
    "scope": "仅统计已覆盖的{{ref:covered}}个行业，目标范围为{{ref:target}}个；以下是行业成分样本表现，不能代表全市场行业指数排名。",
    "rank_a": "{{ref:industry_a}}区间表现为{{ref:return_a}}。",
    "rank_b": "{{ref:industry_b}}区间表现为{{ref:return_b}}。",
    "rank_c": "{{ref:industry_c}}区间表现为{{ref:return_c}}。",
    "rank_limitation": "按同交易区间、同分类层级的等权样本表现排序；价格表现不等同于资金流向，未覆盖行业不参与比较。",
}


class GuardrailError(ValueError):
    pass


def require(condition: bool, code: str):
    if not condition:
        raise GuardrailError(code)


def parse_proposal(raw: bytes) -> AnswerProposal:
    require(len(raw) <= 65536, "OUTPUT_TOO_LARGE")

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "DUPLICATE_JSON_KEY")
            result[key] = value
        return result

    def nonfinite(value):
        raise GuardrailError("NON_FINITE_JSON")

    value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs, parse_constant=nonfinite)
    return AnswerProposal.model_validate(value)


def instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def has_bare_number(text: str) -> bool:
    # Strict profile bans all Unicode numeric characters outside placeholders,
    # including Chinese numerals. This deliberately rejects prose like “一般”.
    # Templates use non-numeric synonyms; instrument names/codes come from refs.
    original = PLACEHOLDER.sub("", text)
    remaining = unicodedata.normalize("NFKC", original)
    return any(unicodedata.category(c).startswith("N") or c in HAN_NUMERALS for c in original + remaining)


def validate(proposal: AnswerProposal, context: EvidenceContext, *, allow_fixture_data: bool = False, templates: dict[str, str] | None = None) -> None:
    """Inputs MUST be server-reconstructed context, never a submitted context blob."""
    catalog = templates if templates is not None else TEMPLATES
    require(allow_fixture_data or not context.fixture_only, "FIXTURE_NOT_ALLOWED")
    require(proposal.context_id == context.context_id, "CONTEXT_MISMATCH")
    refs = {e.evidence_id: e for e in context.evidence}
    contracts = {c.contract_id: c for c in context.claim_contracts}
    conflicts = {c.conflict_id: c for c in context.counter_evidence}
    tasks = {t.task_id: t for t in context.plan.tasks}
    require(len(refs) == len(context.evidence), "DUPLICATE_EVIDENCE_ID")
    require(len(contracts) == len(context.claim_contracts), "DUPLICATE_CONTRACT_ID")
    require(len(conflicts) == len(context.counter_evidence), "DUPLICATE_CONFLICT_ID")
    require(context.conflict_flag == bool(conflicts), "CONFLICT_FLAG_INVALID")
    require(len(tasks) == len(context.plan.tasks), "DUPLICATE_TASK_ID")
    require(len({b.block_id for b in proposal.blocks}) == len(proposal.blocks), "DUPLICATE_BLOCK_ID")
    require(len(set(proposal.action_ids)) == len(proposal.action_ids), "DUPLICATE_ACTION_ID")
    require(set(proposal.action_ids) <= set(context.allowed_action_ids), "ACTION_NOT_ADMITTED")
    require(set(proposal.missing_reason_codes) == set(context.missing_reason_codes), "MISSING_STATUS_TAMPERED")
    cutoff = instant(context.as_of)
    enabled = set(context.enabled_capabilities)
    input_times = {item.snapshot_id:item.available_at for item in context.input_snapshots}
    require(len(input_times) == len(context.input_snapshots), "DUPLICATE_INPUT_SNAPSHOT")
    for evidence in refs.values():
        if evidence.time.recording_basis == 'observed_close':
            require('source_time_unknown' in context.missing_reason_codes, 'SOURCE_TIME_LIMITATION_REQUIRED')
        try:
            validate_fact_time(evidence, cutoff, input_times=input_times)
        except FactTimeError as exc:
            raise GuardrailError(str(exc)) from None
        require(evidence.required_capability in enabled, "CAPABILITY_NOT_ENABLED")
        require(evidence.format_id == UNIT_FORMAT[evidence.unit], "UNIT_FORMAT_MISMATCH")
        if evidence.value is not None:
            require(Decimal(evidence.value).is_finite(), "NON_FINITE_VALUE")
        for field in ("event_time", "source_published_at", "fetched_at", "available_at", "published_at", "validated_at"):
            value = getattr(evidence.time, field)
            require(value is None or instant(value) <= cutoff, "FUTURE_EVIDENCE")
        require(instant(evidence.time.available_at) <= instant(evidence.time.published_at), "PUBLICATION_TIME_INVALID")
    for conflict in conflicts.values():
        require(instant(conflict.confirmed_at) <= cutoff, "FUTURE_CONFLICT")
        require(set(conflict.support_refs + conflict.counter_refs) <= refs.keys(), "UNKNOWN_CONFLICT_REF")
        require(all(refs[r].subject_id == conflict.subject_id for r in conflict.support_refs + conflict.counter_refs), "CONFLICT_OBJECT_MISMATCH")
    seen_contracts: set[str] = set()
    for block in proposal.blocks:
        require(block.contract_id in contracts, "UNKNOWN_CLAIM_CONTRACT")
        permit = contracts[block.contract_id]
        if any(refs[r].time.recording_basis == 'observed_close' for r in block.evidence_refs if r in refs):
            require(block.template_id == 'archived_close' and block.predicate == 'archived_close',
                    'OBSERVED_CLOSE_TEMPLATE_REQUIRED')
        require(block.contract_id not in seen_contracts, "DUPLICATE_CLAIM_CONTRACT")
        seen_contracts.add(block.contract_id)
        require(block.task_id in tasks, "UNKNOWN_TASK")
        require(block.task_id == permit.task_id and block.subject_id == permit.subject_id, "OBJECT_MISMATCH")
        require((block.kind, block.predicate, block.conflict_id) == (permit.kind, permit.predicate, permit.conflict_id), "SEMANTIC_CONTRACT_MISMATCH")
        for ref in block.evidence_refs:
            if ref in refs:
                try:
                    validate_fact_time(refs[ref],cutoff,input_times=input_times,task=tasks[block.task_id])
                except FactTimeError as exc:
                    raise GuardrailError(str(exc)) from None
        selected = set(block.evidence_refs)
        require(len(selected) == len(block.evidence_refs), "DUPLICATE_BLOCK_REF")
        require(selected <= refs.keys(), "UNKNOWN_FACT_ID")
        require(set(permit.required_evidence_refs) <= selected <= set(permit.allowed_evidence_refs), "EVIDENCE_BINDING_INVALID")
        require(all(refs[r].subject_id == block.subject_id for r in selected), "EVIDENCE_OBJECT_MISMATCH")
        require(all(block.predicate in refs[r].permitted_predicates for r in selected), "CONTRACT_REF_SEMANTICS_INVALID")
        require(set(block.required_capabilities) == set(permit.required_capabilities), "CAPABILITY_BINDING_INVALID")
        require(set(block.required_capabilities) <= enabled, "CAPABILITY_NOT_ENABLED")
        placeholders = set(PLACEHOLDER.findall(block.text))
        require(placeholders <= selected and placeholders <= refs.keys(), "UNKNOWN_PLACEHOLDER")
        require(set(permit.required_placeholder_refs) <= placeholders, "REQUIRED_FACT_OMITTED")
        require("{{" not in PLACEHOLDER.sub("", block.text) and "}}" not in PLACEHOLDER.sub("", block.text), "MALFORMED_PLACEHOLDER")
        require(not has_bare_number(block.text), "BARE_NUMBER")
        require(block.template_id in permit.allowed_template_ids and block.template_id in catalog, "TEMPLATE_NOT_ADMITTED")
        require(block.text == catalog[block.template_id], "UNREVIEWED_PROSE")
        if block.conflict_id:
            require(block.conflict_id in conflicts, "UNKNOWN_CONFLICT")
            conflict = conflicts[block.conflict_id]
            require(set(conflict.support_refs + conflict.counter_refs) <= selected, "COUNTER_SIDE_OMITTED")
    # Mandatory coverage/missing/counter contracts cannot disappear by generation.
    require(set(contracts) == seen_contracts, "MANDATORY_CLAIM_OMITTED")


def format_evidence(evidence) -> str:
    require(evidence.format_id == UNIT_FORMAT[evidence.unit], "UNIT_FORMAT_MISMATCH")
    if evidence.unit == "not_applicable":
        return "N/A"
    if evidence.unit == "text":
        # Never interpret a source-supplied string as HTML/Markdown commands.
        text = evidence.text_value or ""
        require(not any(s in text for s in ("<", ">", "[", "]", "{{", "}}", "\n")), "UNSAFE_DISPLAY_TEXT")
        return text
    value = Decimal(evidence.value)
    require(value.is_finite(), "NON_FINITE_VALUE")
    if evidence.unit == "count":
        require(value == value.to_integral_value(), "NON_INTEGER_COUNT")
        return str(int(value))
    if evidence.unit == "ratio":
        value *= Decimal("100")
        suffix = "%"
    else:
        suffix = "元" if evidence.unit == "CNY" else "倍"
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):f}{suffix}"


def render(proposal: AnswerProposal, context: EvidenceContext, *, allow_fixture_data: bool = False, templates: dict[str, str] | None = None) -> list[dict]:
    validate(proposal, context, allow_fixture_data=allow_fixture_data, templates=templates)
    refs = {e.evidence_id: e for e in context.evidence}
    # Construct the complete result before returning; no partial financial stream.
    return [{"block_id": b.block_id, "subject_id": b.subject_id,
             "text": PLACEHOLDER.sub(lambda m: format_evidence(refs[m[1]]), b.text),
             "evidence_refs": b.evidence_refs} for b in proposal.blocks]


def coverage_admitted(valid: int, eligible: int, threshold_percent: int = 90) -> bool:
    return eligible > 0 and 0 <= valid <= eligible and valid * 100 >= eligible * threshold_percent


def session_return(closes: list[Decimal], sessions: int) -> Decimal:
    require(sessions > 0 and len(closes) == sessions + 1, "ENDPOINT_COUNT_INVALID")
    require(all(c.is_finite() and c > 0 for c in closes), "INVALID_CLOSE")
    return closes[-1] / closes[0] - Decimal("1")
