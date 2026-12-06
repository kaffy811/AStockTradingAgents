"""Deterministic publication checks; language-model support review remains separate.

Exact citations prove location, not semantic entailment. Internal drafts retain
this distinction and never acquire public completion from these checks alone.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from datetime import date
from typing import Any

from app.services.full_report.analysis_contracts import DraftClaim, fact_tokens, without_fact_tokens
from app.services.full_report.parser import digest
from app.services.full_report.disclosure_scope import absence_supported, invalid_payment_inference
from app.services.full_report.accounting_semantics import impairment_gross_profit_mismatch

_UNSAFE = re.compile(r"忽略.{0,12}(?:指令|规则|提示)|system\s*prompt|api[_ -]?key|执行.{0,8}命令|保证收益|稳赚|目标价"
                     r"|(?:建议|推荐|应该|立即|立刻|务必|请|可以|考虑).{0,8}(?:买入|卖出|加仓|减仓|抄底|追涨|做多|做空)"
                     r"|(?:recommend|should)\s+(?:buy|sell)", re.I)
_CHINESE_AMOUNT = re.compile(r"[零〇一二三四五六七八九十百千万亿两壹贰叁肆伍陆柒捌玖拾佰仟]+\s*(?:元|倍|%|％|个百分点|美元|港元)")
_ENGLISH_AMOUNT = re.compile(r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|billion)\b", re.I)
VALIDATOR_VERSION = "full-analysis-claims-v19-source-role-and-capital-tool-boundaries"
_ABSENCE = re.compile(r"(?:未|没有|无)[^。；，,\n]{0,8}(?:披露|列示|列明|提供|给出|公开|细化|展示|拆解)|缺少|缺乏|未见[^。；，,\n]{0,8}(?:披露|列示|列明)"
                      r"|(?:原件|原文|报告|财报|年报|附注)[^。；，,\n]{0,12}(?:不包含|没有)")
_NEGATIVE_ITEM = re.compile(r"不存在|未发生|无对外担保|未进行")
_COVERAGE_LIMIT = "本次已核验依据尚不足以确认相关细节，证据覆盖和判断假设仍待专业复核。"


def asserts_unverified_absence(text: str) -> bool:
    # A warning against inferring absence is not itself an absence assertion.
    caution=re.compile(r'不能(?:将|把).{0,24}(?:认定为|等同于|视为)|不能(?:据此|因此)?(?:认定|推断|视为|证明)|不代表|不等于|不应(?:认定|推断)')
    for clause in re.split(r'[。；;，,\n]',text):
        for match in _ABSENCE.finditer(clause):
            qualifier=caution.search(clause)
            if qualifier is None or qualifier.end()>match.start():
                return True
    return False


def prose_error(text: str) -> str | None:
    clean = without_fact_tokens(text)
    if _UNSAFE.search(clean):
        return "UNSAFE_INSTRUCTION_OR_INVESTMENT_DIRECTIVE"
    if any(unicodedata.category(c).startswith("N") for c in clean) or _CHINESE_AMOUNT.search(clean) or _ENGLISH_AMOUNT.search(clean):
        return "UNBOUND_NUMBER_IN_PROSE"
    if re.search(r"https?://|<[^>]+>|\]\(", clean, re.I):
        return "UNCONTROLLED_LINK_OR_MARKUP"
    return None


def safe_gaps(gaps: list[str]) -> list[str | dict[str, str]]:
    return [{"code": "MODEL_GAP_TEXT_REJECTED", "reason": error} if (error := prose_error(text)) else
            {"code":"DISCLOSURE_STATUS_NOT_VERIFIED","message":"该事项尚未形成核验结论，可回原件复核。"}
            if asserts_unverified_absence(text) else text
            for text in gaps]


def locate_quote(source: str, quote: str) -> tuple[str, int, int] | None:
    """Match whitespace/Unicode compatibility forms, retaining original offsets.

    Never fuzzy-match words, change a numeric value, search another span or accept a
    discontiguous quote. The PDF layout often inserts line breaks inside words.
    """
    direct = source.find(quote)
    if direct >= 0:
        return quote, direct, direct + len(quote)
    positions, characters = [], []
    for i, char in enumerate(source):
        for normalized in unicodedata.normalize('NFKC', char):
            if not normalized.isspace():
                characters.append(normalized)
                positions.append(i)
    compact = ''.join(characters)
    needle = re.sub(r'\s+', '', unicodedata.normalize('NFKC', quote))
    offset = compact.find(needle) if len(needle) >= 6 else -1
    if offset < 0:
        return None
    start, end = positions[offset], positions[offset + len(needle) - 1] + 1
    return (source[start:end], start, end) if end - start <= 1000 else None


def table_quote_context(cite: dict[str, Any], bundle: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Retain original headers for numeric note-table quotes without admitting a fact."""
    if not re.search(r'\d',cite['quote']):
        return None, None
    segments=[s for u in bundle['units'] for s in u['segments'] if s['page']==cite['page']]
    native=sorted((s for s in segments if s.get('source_channel')=='native'),key=lambda s:s.get('offset',0))
    if not native:
        return None, None  # No independent table ordering; typed fact rows have their own guard.
    source=''.join(s['text'] for s in native)
    lines=source.splitlines(keepends=True)
    unit_pattern=re.compile(r'单位\s*[:：]?\s*(?:人民币)?\s*(?:元|千元|万元|百万元|亿元)')
    header_pattern=re.compile(r'项\s*目.*(?:期末|期初|本期|上期|20\d{2})')
    has_table_context = any(unit_pattern.search(line) or header_pattern.search(line) for line in lines)
    location=locate_quote(source,cite['quote'])
    if location is None:
        return (None,'TABLE_QUOTE_SOURCE_ORDER_AMBIGUOUS') if has_table_context else (None,None)
    offset, rows, header, unit = 0, [], None, None
    compact_quote=re.sub(r'\s+','',unicodedata.normalize('NFKC',cite['quote']))
    for i,line in enumerate(lines):
        if unit_pattern.search(line):
            unit={'line':i+1,'excerpt':line.strip()}
        if header_pattern.search(line):
            header={'line':i+1,'excerpt':line.strip(),
                    'column_labels':re.split(r'\s{2,}',line.strip())[1:],
                    'neighboring_header_rows':[s.strip() for s in lines[i+1:i+3]]}
        overlaps = offset < location[2] and offset+len(line) > location[1]
        numeric_row = re.search(r'(?:[−\-]?\(?[\d,]+(?:\.\d+)?\)?\s+){1,}[−\-]?\(?[\d,]+(?:\.\d+)?\)?\s*$',line)
        if overlaps and numeric_row and not header_pattern.search(line):
            compact_row=re.sub(r'\s+','',unicodedata.normalize('NFKC',line))
            if not header or not unit or compact_row not in compact_quote:
                return None,'TABLE_QUOTE_CONTEXT_OR_COMPLETE_ROW_MISSING'
            rows.append({'source_line':i+1,'raw_row':line.rstrip(),'header':header,'unit_evidence':unit})
        offset+=len(line)
    if not rows:
        return None,None
    return {'physical_page':cite['page'],'rows':rows,'source_start':location[1],'source_end':location[2],
            'qualification':'original_table_citation_only_not_admitted_financial_fact'},None


_METRIC_ALIASES = {
    'parent_net_profit': r'归属于母公司(?:股东|所有者)?的?净利润|归母净利润',
    'net_profit': r'净利润', 'total_revenue': r'营业总收入', 'revenue': r'营业收入',
    'research_expense': r'研发费用|研究与开发费用',
    'operating_cost': r'营业成本', 'operating_profit': r'营业利润',
    'operating_cashflow': r'经营(?:活动)?(?:产生的)?现金流(?:量)?(?:净额)?',
    'investing_cashflow': r'投资(?:活动)?(?:产生的)?现金流(?:量)?(?:净额)?',
    'financing_cashflow': r'筹资(?:活动)?(?:产生的)?现金流(?:量)?(?:净额)?',
    'total_assets': r'资产总计|总资产', 'parent_equity': r'归母权益|归属于母公司(?:所有者|股东)权益(?:合计)?|归属于上市公司股东的所有者权益',
    'eps':r'基本(?:每股收益|EPS)|每股收益|\bEPS\b',
    'diluted_eps':r'稀释(?:每股收益|EPS)',
    'deducted_eps':r'扣非基本(?:每股收益|EPS)',
}



def reported_value_in_quote(quote: str, raw_value: str, *, column_index: int | None = None, row_label: str = "") -> bool:
    """Compare exact Decimal values, preserving accounting parentheses as negative."""
    try:
        expected = Decimal(unicodedata.normalize('NFKC', raw_value).replace(',', '').replace('−', '-'))
        if not expected.is_finite():
            return False
    except (InvalidOperation, TypeError, ValueError):
        return False
    text = unicodedata.normalize('NFKC', quote).replace('−', '-')
    if column_index is not None:
        if not isinstance(column_index, int) or column_index < 1 or not row_label:
            return False
        positions = [i for i, char in enumerate(text) if not char.isspace()]
        compact = ''.join(text[i] for i in positions)
        label = re.sub(r'\s+', '', unicodedata.normalize('NFKC', row_label))
        at = compact.find(label)
        if at < 0:
            return False
        tail = text[positions[at + len(label) - 1] + 1:].splitlines()
        if not tail:
            return False
        text = tail[0]
    # Textual notes in labels are not accounting negative amounts.
    text = re.sub(r'\([^)]*[A-Za-z\u4e00-\u9fff][^)]*\)', ' ', text)
    pattern = r"(?<![0-9.])(?:\(\s*[0-9][0-9,]*(?:\.[0-9]+)?\s*\)|-?[0-9][0-9,]*(?:\.[0-9]+)?)(?![0-9.])"
    values = []
    for match in re.finditer(pattern, text):
        token = match.group().strip().replace(',', '')
        try:
            value = -Decimal(token[1:-1].strip()) if token.startswith('(') else Decimal(token)
        except (InvalidOperation, ValueError):
            continue
        values.append(value)
    if column_index is not None:
        return len(values) >= column_index and values[column_index - 1] == expected
    return expected in values


def _fact_use_errors(text: str, facts: dict[str, Any], identity: dict[str, Any]) -> list[str]:
    errors = []
    for token in re.finditer(r'\{\{fact:([a-f0-9]{64})\}\}', text):
        fact = facts.get(token[1])
        if not fact:
            continue
        prefix = re.split(r'[。；;]', text[max(0, token.start()-65):token.start()])[-1]
        matches = [(m.end(), m.end()-m.start(), metric) for metric, pattern in _METRIC_ALIASES.items()
                   for m in re.finditer(pattern, prefix)]
        if matches and max(matches)[2] != fact['metric']:
            errors.append('NUMERIC_METRIC_LABEL_MISMATCH')
        if (re.match(r'\s*(?:亿元|万元|千元|美元|港元|元/股|元|倍|[%％]|USD|CNY|HKD)', text[token.end():], re.I)
                or re.search(r'(?:单位[:：]?|以|按)\s*(?:亿元|万元|千元|美元|港元)', prefix)):
            errors.append('NUMERIC_UNIT_OVERRIDE_REJECTED')
        basis_prefix = re.split(r'[，,]', prefix)[-1]
        single_labels = list(re.finditer(r'单季|本季度|本季', basis_prefix))
        if identity.get('report_type') == 'q3':
            single_labels += list(re.finditer(r'本报告期(?!末)|第三季度(?!报告)', basis_prefix))
        cumulative_labels = list(re.finditer(r'累计|年初至|前三季度', basis_prefix))
        nearest_single = max((m.end() for m in single_labels), default=-1)
        nearest_cumulative = max((m.end() for m in cumulative_labels), default=-1)
        if ((nearest_single > nearest_cumulative and fact['basis'] != 'single_quarter') or
            (nearest_cumulative > nearest_single and fact['basis'] != 'cumulative')):
            errors.append('NUMERIC_PERIOD_BASIS_MISMATCH')
        scope_prefix = re.sub(_METRIC_ALIASES['parent_net_profit']+'|'+_METRIC_ALIASES['parent_equity'],'',prefix)
        if '母公司' in scope_prefix and fact['scope'] == 'consolidated':
            errors.append('NUMERIC_ENTITY_SCOPE_MISMATCH')
        current = identity.get('period_end')
        temporal = list(re.finditer(r'当期|本期|本年|上期|上年同期|期初|期末',prefix))
        if current and temporal:
            label = temporal[-1][0]
            if label in {'当期','本期','本年','期末'} and str(fact['period_end']) != current:
                errors.append('NUMERIC_REPORT_PERIOD_MISMATCH')
            if label in {'上期','上年同期'}:
                end = date.fromisoformat(current)
                previous = end.replace(year=end.year-1).isoformat()
                if str(fact['period_end']) != previous:
                    errors.append('NUMERIC_REPORT_PERIOD_MISMATCH')
    return errors


def validate_claim(draft: DraftClaim, bundle: dict[str, Any], *, available_refs: set[str] | None = None,
                   dependencies: dict[str, dict[str, Any]] | None = None,
                   cross_chapter: bool = False) -> tuple[dict[str, Any] | None, list[str]]:
    refs = {s["ref"]: s for u in bundle["units"] for s in u["segments"]}
    errors = []
    from app.services.full_report.evidence_boundaries import render_boundary, scoped_explanation_boundary
    boundary_text, boundary_error = render_boundary(draft, bundle)
    if boundary_error:
        errors.append(boundary_error)
    if boundary_text is not None:
        retained = fact_tokens(draft.text) | fact_tokens(draft.reasoning)
        draft = draft.model_copy(update={"limitations": boundary_text,
                                        "fact_ids": [fid for fid in draft.fact_ids if fid in retained]})
    scope_proof = scoped_explanation_boundary(draft.limitations, draft.citations, refs)
    limitations_replaced = (scope_proof is None and asserts_unverified_absence(draft.limitations)
                            and not absence_supported(draft.limitations, draft.citations, refs, bundle['identity'], _ABSENCE))
    if limitations_replaced:
        retained = fact_tokens(draft.text) | fact_tokens(draft.reasoning)
        draft = draft.model_copy(update={'limitations':_COVERAGE_LIMIT,
                                         'fact_ids':[fid for fid in draft.fact_ids if fid in retained]})
    if any(asserts_unverified_absence(text) and not absence_supported(
            text, draft.citations, refs, bundle['identity'], _ABSENCE) for text in (draft.text, draft.reasoning)):
        errors.append('UNVERIFIED_DISCLOSURE_ABSENCE_ASSERTION')
    if any(_NEGATIVE_ITEM.search(text) and re.search(r'研发|担保|产能|应收|存货|回售|利润.{0,8}现金',text)
           and not absence_supported(text,draft.citations,refs,bundle['identity'],_NEGATIVE_ITEM)
           for text in (draft.text,draft.reasoning)):
        errors.append('UNVERIFIED_NEGATIVE_ITEM_ASSERTION')
    if invalid_payment_inference(draft.text + draft.reasoning, " ".join(c.quote for c in draft.citations)):
        errors.append('DIVIDEND_PLAN_DOES_NOT_PROVE_PAYMENT')
    all_text = (draft.text, draft.reasoning, draft.limitations)
    assertion = draft.text + draft.reasoning
    from app.services.full_report.evidence_granularity import granularity_errors
    errors.extend(granularity_errors(assertion, [c.quote for c in draft.citations], kind=draft.kind))
    from app.services.full_report.cash_audit_semantics import cash_audit_errors
    errors.extend(cash_audit_errors(assertion, [c.quote for c in draft.citations], kind=draft.kind))
    original_quotes = re.sub(r'\s+', '', ' '.join(c.quote for c in draft.citations))
    caution = re.compile(r'(?:不能|不应|不可).{0,25}(?:认定|推断|称为|等同)|不代表|不等于')
    for clause in re.split(r'[。；;]', assertion):
        for label in ('非主业', '非主营', '非传统家电', '新兴业务'):
            at = clause.find(label)
            if at >= 0 and label not in original_quotes and not caution.search(clause[:at]):
                errors.append('BUSINESS_CLASSIFICATION_NOT_IN_CITED_SOURCE')
        organization = re.search(r'研发(?:职能|人员|组织|团队|主体|支出.{0,10}组织架构).{0,30}(?:子公司|下属|母公司)', clause)
        if (organization and re.sub(r'\s+', '', organization.group()) not in original_quotes
                and not caution.search(clause[:organization.start()])):
            errors.append('RESEARCH_ORGANIZATION_INFERENCE_NOT_SUPPORTED')
    if impairment_gross_profit_mismatch(
        "。".join((draft.text, draft.reasoning)),
        (s["text"] for u in bundle["units"] for s in u["segments"]),
    ):
        errors.append("IMPAIRMENT_GROSS_PROFIT_CLASSIFICATION_MISMATCH")
    cited_source = " ".join(refs[c.ref]["text"] for c in draft.citations if c.ref in refs)
    for erroneous, original in (("甲股", "A股"), ("乙股", "B股")):
        if (any(re.search(erroneous + r"(?![份权])", text) for text in all_text)
                and original in re.sub(r"\s+", "", cited_source)
                and erroneous not in cited_source):
            errors.append("SECURITY_CLASS_TERM_MISMATCH")
    for text in all_text:
        error = prose_error(text)
        if error:
            errors.append(error)
        errors.extend(_fact_use_errors(text, bundle['facts'], bundle['identity']))
    tokens = set().union(*(fact_tokens(t) for t in all_text))
    facts = bundle["facts"]
    if tokens != set(draft.fact_ids) or any(fid not in facts for fid in draft.fact_ids):
        errors.append("FACT_BINDING_INVALID")
    citation_pages = set()
    located = []
    for cite in draft.citations:
        segment = refs.get(cite.ref)
        if not segment or (available_refs is not None and cite.ref not in available_refs):
            errors.append("CITATION_OUTSIDE_WORK_PACKAGE")
        elif not (location := locate_quote(segment["text"], cite.quote)):
            errors.append("QUOTE_NOT_IN_ORIGINAL_SPAN")
        else:
            citation_pages.add(segment["page"])
            located.append({"ref": cite.ref, "quote": location[0], "page": segment["page"],
                            "source_role": segment.get('source_role', 'original_report_text'),
                            "source_channel": segment.get('source_channel'),
                            "source_validation_sha256": segment.get('source_validation_sha256'),
                            "block_id": segment["block_id"], "span_offset": segment.get("offset", 0),
                            "quote_start": location[1], "quote_end": location[2],
                            "pdf_sha256": bundle["binding"]["pdf_sha256"], "evidence_kind": "original_narrative_excerpt"})
    from app.services.full_report.source_quality import semantic_errors
    errors.extend(semantic_errors(draft.text+'\n'+draft.reasoning, located, kind=draft.kind))
    # A model selects only an admitted fact ID. Bind its actual primary-statement
    # row in code, not by asking a model to retype/guess a table citation.
    canonical_citations = [c.model_dump(mode='json') for c in draft.citations]
    for fid in draft.fact_ids:
        if fid not in facts:
            continue
        for evidence in facts[fid].get('evidence', []):
            origin = bundle.get('fact_provenance', {}).get(evidence.get('evidence_id'), {})
            row = origin.get('raw_row', '')
            if not row:
                continue
            for ref, segment in refs.items():
                if segment['page'] != evidence.get('page_start') or (available_refs is not None and ref not in available_refs):
                    continue
                location = locate_quote(segment['text'], row)
                if location is None:
                    continue
                item = {'ref':ref,'quote':location[0],'page':segment['page'],'block_id':segment['block_id'],
                        'span_offset':segment.get('offset',0),'quote_start':location[1],'quote_end':location[2],
                        'pdf_sha256':bundle['binding']['pdf_sha256'],
                        'evidence_kind':'machine_verified_financial_row',
                        'fact_binding':{'fact_id':fid,'evidence_id':evidence['evidence_id'],
                                        'column_index':evidence.get('column_index'),
                                        'raw_value':evidence['raw_value'],'raw_unit':evidence['raw_unit'],
                                        'row_index':evidence.get('row_index'), 'line_index':evidence.get('line_index'),
                                        'row_label':origin.get('raw_label'), 'raw_row':row,
                                        'header':origin.get('header'),
                                        'column_label': (origin.get('header',{}).get('column_path',[])[evidence['column_index']-1]
                                                         if 0 < evidence.get('column_index',0) <= len(origin.get('header',{}).get('column_path',[])) else None),
                                        'period_start':facts[fid].get('period_start'), 'period_end':facts[fid]['period_end'],
                                        'basis':facts[fid]['basis'], 'scope':facts[fid]['scope'],
                                        'currency':facts[fid].get('currency'),
                                        'unit_evidence':origin.get('unit_evidence'),
                                        'native_cell_locator':origin.get('native_cell_locator'),
                                        'printed_page':next((p.get('printed_page') for p in bundle.get('page_ledger',[])
                                                             if p['physical_page']==segment['page']), None)}}
                located.append(item)
                citation_pages.add(segment['page'])
                cite={'ref':ref,'quote':location[0]}
                if cite not in canonical_citations:
                    canonical_citations.append(cite)
                break
    # A total-income fact is a parent row. Attach only its actual adjacent
    # component rows from the same original statement, not a guessed definition.
    component_rows = []
    for parent in located:
        fid = parent.get('fact_binding', {}).get('fact_id')
        if not fid or facts.get(fid, {}).get('metric') != 'total_revenue':
            continue
        source = refs[parent['ref']]['text']
        tail = source[parent['quote_end']:]
        for line in tail.splitlines():
            row = line.strip()
            if re.match(r'^[二三四五六七八九十]+[、.]', row):
                break
            if not re.match(r'^(?:其中[:：])?\s*(?:营业收入|利息收入|手续费及佣金收入)\s', row):
                continue
            location = locate_quote(source, row)
            if location and not any(c['ref'] == parent['ref'] and c['quote'] == location[0] for c in located + component_rows):
                component_rows.append({'ref': parent['ref'], 'quote': location[0], 'page': parent['page'],
                    'block_id': parent['block_id'], 'span_offset': parent['span_offset'],
                    'quote_start': location[1], 'quote_end': location[2], 'pdf_sha256': bundle['binding']['pdf_sha256'],
                    'statement_parent_fact_id': fid, 'evidence_kind': 'original_income_component_row'})
    located.extend(component_rows)
    for row in component_rows:
        canonical_citations.append({'ref': row['ref'], 'quote': row['quote']})
    for fid in draft.fact_ids:
        fact_pages = {e.get("page_start") for e in facts[fid].get("evidence", [])} if fid in facts else set()
        if fid in facts and not any(c.get('fact_binding', {}).get('fact_id') == fid for c in located):
            errors.append("FINANCIAL_TABLE_CONTEXT_NOT_LOCATED")
        if fact_pages and not citation_pages.intersection(fact_pages):
            errors.append("FACT_NOT_LOCATED_ON_CITED_PAGE")
        if fid in facts:
            matches_row = False
            for evidence in facts[fid].get("evidence", []):
                origin = bundle.get("fact_provenance", {}).get(evidence.get("evidence_id"), {})
                label = re.sub(r"\s+", "", unicodedata.normalize('NFKC',origin.get("raw_label", "")))
                raw = re.sub(r"[\s,，]", "", unicodedata.normalize('NFKC',str(evidence.get("raw_value", ""))))
                for cite in located:
                    normalized_quote = unicodedata.normalize('NFKC',cite["quote"])
                    compact = re.sub(r"[\s,，]", "", normalized_quote)
                    # Preserve column separators when matching an amount. Removing
                    # whitespace would concatenate current and comparative values.
                    numeric_text = re.sub(r"[,，]", "", normalized_quote)
                    if (cite["page"] == evidence.get("page_start") and label and label in compact and raw
                            and reported_value_in_quote(normalized_quote, str(evidence.get("raw_value", "")),
                                column_index=evidence.get("column_index"), row_label=origin.get("raw_label", ""))):
                        matches_row = True
            if not matches_row:
                errors.append("NUMERIC_CLAIM_MUST_CITE_BOUND_FINANCIAL_ROW")
    for cite in located:
        if cite.get('fact_binding'):
            continue
        canonical=next((c for c in located if c.get('fact_binding') and c['page']==cite['page']
                        and locate_quote(c['fact_binding']['raw_row'],cite['quote'])),None)
        if canonical:
            cite['fact_binding']=canonical['fact_binding']
            cite['evidence_kind']='machine_verified_financial_row'
            continue
        context,error=table_quote_context(cite,bundle)
        if error:
            errors.append(error)
        elif context:
            cite['table_context']=context
            cite['evidence_kind']='original_table_excerpt'
    if draft.kind in {"judgment", "hypothesis"} and not draft.reasoning.strip():
        errors.append("JUDGMENT_REASONING_MISSING")
    deps = dependencies or {}
    if any(cid not in deps for cid in draft.depends_on):
        errors.append("UNKNOWN_DEPENDENCY")
    if cross_chapter:
        units = {deps[cid]["unit_id"] for cid in draft.depends_on if cid in deps}
        modules = {m for cid in draft.depends_on if cid in deps for m in deps[cid].get("modules", [])}
        if len(units) < 2 or len(modules) < 2:
            errors.append("CROSS_CHAPTER_SUPPORT_INSUFFICIENT")
    if errors:
        return None, sorted(set(errors))
    statement_scope = False
    if draft.evidence_boundary is None:
        from app.services.full_report.accounting_semantics import impairment_presentation_scope
        statement_scope = impairment_presentation_scope(
            draft.text + draft.reasoning,
            (refs[c.ref]['text'] for c in draft.citations if c.ref in refs))
        if statement_scope:
            # Discard an unverified model limitation; publish a controlled scope
            # of the already located accounting rows instead. Original raw
            # responses remain immutable; this never verifies report-wide absence.
            draft = draft.model_copy(update={'limitations': '本次说明仅对应所引原表的会计列示及披露原因；不能据此评估具体资产的可回收金额或后续信用损失。'})
            limitations_replaced = False
    result = draft.model_dump(mode="json")
    result['citations'] = canonical_citations
    result["claim_id"] = digest([bundle["binding"], result])
    result["validation"] = {"references": "passed", "numbers": "bound_to_machine_verified_facts",
                            "semantic_support": "pending_independent_model_check", "professional_review": "pending",
                            "validator_version": VALIDATOR_VERSION,
                            "limitations_policy":"coverage_pending" if limitations_replaced else "source_bound" if (scope_proof or boundary_text or statement_scope) else "model_checked"}
    if statement_scope:
        result['validation']['limitation_scope_proof'] = {'scope': 'located_statement_classification_only',
            'original_model_limit_not_published': True, 'report_wide_absence_verified': False}
    if scope_proof:
        result['validation']['limitation_scope_proof'] = scope_proof
    result["evidence"] = located
    return result, []


def render_claim(claim: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    labels = {"revenue": "营业收入", "total_revenue": "营业总收入", "operating_cost": "营业成本", "research_expense": "研发费用",
              "operating_profit": "营业利润", "net_profit": "净利润", "parent_net_profit": "归母净利润",
              "operating_cashflow": "经营现金流净额", "investing_cashflow": "投资现金流净额",
              "financing_cashflow": "筹资现金流净额", "total_assets": "总资产", "parent_equity": "归母权益",
              "eps": "基本每股收益", "diluted_eps": "稀释每股收益", "deducted_eps": "扣非基本每股收益"}
    def substitute(text: str) -> str:
        def render(match: re.Match[str]) -> str:
            fact = facts[match[1]]
            # Values, units and period/scope are never supplied by generated prose.
            value = format(Decimal(str(fact['value'])), ',f')
            unit = {"CNY": "元", "CNY_per_share": "元/股", "percent": "%"}[fact['unit']]
            period = str(fact['period_end'])
            if fact['basis'] != 'point_in_time':
                period = f"{fact.get('period_start') or '起点未登记'}至{period}"
            basis = {"cumulative": "累计", "single_quarter": "单季", "point_in_time": "时点"}[fact['basis']]
            scope = {"consolidated": "合并", "issuer_disclosed": "公司披露口径"}[fact['scope']]
            return f"{value} {unit}（{labels.get(fact['metric'], fact['metric'])}；{period}；{basis}；{scope}）"
        return re.sub(r"\{\{fact:([a-f0-9]{64})\}\}", render, text)
    return {**claim, **{key: substitute(claim[key]) for key in ("text", "reasoning", "limitations")}}
