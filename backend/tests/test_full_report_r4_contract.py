"""R4 evidence boundaries, citation fidelity and fixed publication denominator."""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.services.full_report.analysis_contracts import DraftClaim, Citation
from app.services.full_report.analysis_validation import validate_claim, locate_quote, table_quote_context
from app.services.full_report.analysis_engine import _quote_options, _economic_facts, _merge_exact_claims
from app.services.full_report.content_readiness import interpretation, TOPICS, topic_diagnostics
from app.services.full_report.evidence_boundaries import scoped_explanation_boundary
from tests.test_full_report_direct_evidence import bundle


def draft(source: str, *, target: str | None = None, **updates) -> tuple[DraftClaim, dict]:
    b = bundle(source)
    ref = b['units'][0]['segments'][0]['ref']
    values = {'kind': 'judgment', 'text': '该业务范围对应已披露的收入构成。',
              'reasoning': '收入来源的分布可能影响经营结果的集中程度。',
              'limitations': '但该项收入本身不能证明各项业务均可持续盈利。',
              'citations': [{'ref': ref, 'quote': source}]}
    if target:
        values['evidence_boundary'] = {'scope': 'cited_evidence_only', 'target': target, 'source_refs': [ref]}
    values.update(updates)
    return DraftClaim.model_validate(values), b


def test_typed_boundary_renders_only_a_cited_subject_not_report_absence():
    d, b = draft('公司产品业务收入来自所列经营业务。', target='business_mix_not_profit',
                 limitations='整份报告没有披露任何利润。')
    c, errors = validate_claim(d, b)
    assert not errors and c
    assert '整份报告' not in c['limitations']
    assert c['validation']['limitations_policy'] == 'source_bound'
    assert interpretation(c)
    assert c['evidence_boundary']['source_refs'] == [d.citations[0].ref]


@pytest.mark.parametrize('change,code', [
    ({'target': 'audit_not_assurance'}, 'INFERENCE_BOUNDARY_SUBJECT_MISMATCH'),
    ({'source_refs': ['unseen']}, 'INFERENCE_BOUNDARY_SOURCE_NOT_CITED'),
    ({'target': 'comparison_not_cause'}, 'INFERENCE_BOUNDARY_COMPARISON_NOT_BOUND'),
    ({'target': 'cross_chapter_not_forecast'}, 'INFERENCE_BOUNDARY_CROSS_SUPPORT_MISSING'),
])
def test_boundary_cannot_override_unrelated_or_unbound_source(change, code):
    d, b = draft('公司业务收入来自所列经营业务。', target='business_mix_not_profit')
    raw = d.model_dump(); raw['evidence_boundary'].update(change)
    c, errors = validate_claim(DraftClaim.model_validate(raw), b)
    assert c is None and code in errors


def test_typed_boundary_never_clears_false_absence_in_main_assertion():
    d, b = draft('公司业务收入来自所列经营业务。', target='business_mix_not_profit',
                 text='公司未披露研发明细。')
    c, errors = validate_claim(d, b)
    assert c is None and 'UNVERIFIED_DISCLOSURE_ABSENCE_ASSERTION' in errors


def test_locally_scoped_issuer_explanation_is_not_a_full_report_absence():
    source = '资产减值损失变动主要系存货跌价损失增加所致。'
    d, b = draft(source, limitations='季报披露的变动原因属于定性简要说明，未展示具体计提资产的库龄结构及评估测算。')
    c, errors = validate_claim(d, b)
    assert not errors and c['validation']['limitations_policy'] == 'source_bound'
    assert c['validation']['limitation_scope_proof']['does_not_establish_report_wide_absence']
    assert interpretation(c)
    bad = d.model_copy(update={'limitations': '整份季报未披露任何存货减值测算。'})
    c, errors = validate_claim(bad, b)
    assert not errors and c['validation']['limitations_policy'] == 'coverage_pending'
    assert not interpretation(c)


def test_scoped_boundary_requires_matched_explanation_subject_and_quote():
    refs = {'r': {'text': '主要系偿还借款所致。'}}
    citations = [Citation(ref='r', quote='主要系偿还借款所致。')]
    assert scoped_explanation_boundary('原件本行未拆解借款品种和利率。', citations, refs)
    assert scoped_explanation_boundary('原件本行未展示存货库龄测算。', citations, refs) is None
    assert scoped_explanation_boundary('该引用行未列示担保事项。', citations, refs) is None
    source = '信用减值损失主要系坏账损失增加所致。'
    citations = [Citation(ref='r', quote=source)]; refs = {'r': {'text': source}}
    assert scoped_explanation_boundary('原件本行未披露账龄及可收回金额，因此整份报告从未披露应收明细。', citations, refs) is None
    assert scoped_explanation_boundary('原件本行未展示账龄；所有报告均未披露应收明细。', citations, refs) is None


@pytest.mark.parametrize('reason', ['公司解释变动原因系收回投资增加。', '公司将变化归因于偿还借款。', '披露原因与偿债增加相一致。'])
def test_supported_economic_explanation_not_rejected_for_equivalent_verbs(reason):
    assert interpretation({'kind': 'issuer_explanation', 'reasoning': reason,
                           'limitations': '不能将该项主因外推为全部投资标的的处置安排。'})


def test_complete_row_recognizes_spaced_project_header_and_keeps_columns():
    source = '单位：人民币千元\n项  目   2025年1-9月  2024年1-9月\n研发费用  (100)  (90)\n'
    b = bundle(source)
    context, error = table_quote_context({'page': 1, 'quote': '研发费用  (100)  (90)'}, b)
    assert error is None and context and context['rows'][0]['header']
    _, error = table_quote_context({'page': 1, 'quote': '研发费用  (100)'}, b)
    assert error == 'TABLE_QUOTE_CONTEXT_OR_COMPLETE_ROW_MISSING'


def test_citation_suggestions_keep_wrapped_causal_sentence_and_offsets():
    source = '公允价值变动主要系权益工具投资的变动所\n         致\n营业收入  100  90\n'
    options = _quote_options([{'ref': 'r', 'text': source, 'source_channel': 'native'}])
    assert any('所' in c['quote'] and '致' in c['quote'] for c in options)
    assert not any(c['quote'].endswith('所') for c in options)
    assert all(locate_quote(source, c['quote']) for c in options)
    padded = '营业收入' + ' ' * 400 + '100   90'
    options = _quote_options([{'ref': 'r', 'text': padded, 'source_channel': 'native'}])
    assert options and len(options[0]['quote']) <= 300
    assert locate_quote(padded, options[0]['quote']) == (padded, 0, len(padded))


def test_model_fact_dedup_does_not_discard_different_values_or_scopes():
    f = {'fact_id': 'a', 'metric': 'revenue', 'value': '100', 'scope': 'consolidated', 'period_end': '2025-09-30'}
    assert len(_economic_facts([f, {**f, 'fact_id': 'b'}])) == 1
    assert len(_economic_facts([f, {**f, 'fact_id': 'b', 'scope': 'issuer'}])) == 2
    assert len(_economic_facts([f, {**f, 'fact_id': 'b', 'value': '90'}])) == 2


def test_exact_duplicate_presentation_does_not_rewrite_or_remove_dependency():
    c = {'claim_id': 'a', 'kind': 'judgment', 'text': '同一事实。', 'reasoning': '相同推理。',
         'limitations': '相同边界。', 'depends_on': []}
    originals = [c, {**c, 'claim_id': 'b'}]; before = copy.deepcopy(originals)
    kept, removed = _merge_exact_claims(originals, {'facts': {}})
    assert [r['claim_id'] for r in kept] == ['a'] and removed == ['b'] and originals == before
    kept, removed = _merge_exact_claims(originals + [{**c, 'claim_id': 'c', 'depends_on': ['b']}], {'facts': {}})
    assert 'b' in {r['claim_id'] for r in kept}


@pytest.mark.parametrize('text,reason,code', [
    ('业务收入显示非主业迅速成长。', '收入变化可能影响经营结果。', 'BUSINESS_CLASSIFICATION_NOT_IN_CITED_SOURCE'),
    ('研发费用体现技术投入。', '研发职能主要分布于下属子公司。', 'RESEARCH_ORGANIZATION_INFERENCE_NOT_SUPPORTED'),
])
def test_business_labels_and_organization_cannot_be_inferred_from_amounts(text, reason, code):
    d, b = draft('公司业务收入和研发费用列示于财务报表。', text=text, reasoning=reason)
    c, errors = validate_claim(d, b)
    assert c is None and code in errors


def test_reference_registry_covers_25_topics_without_changing_samples_or_questions():
    root = Path(__file__).parents[1]
    current = json.loads((root / 'app/services/full_report/beta_pilot_cases.json').read_text())
    old = json.loads((root.parent / 'HKNA/update_report/assets/full-report-tonight-release/beta-pilot-v1-before-25-topics.json').read_text())
    assert len(current['samples']) == len(old['samples']) == 8
    for new, previous in zip(current['samples'], old['samples']):
        assert set(new['reference_topic_ids']) == {f'{t.module}.{t.key}' for t in TOPICS}
        assert new['sample_id'] == previous['sample_id'] and new['pdf_sha256'] == previous['pdf_sha256']
        assert new['followups'] == previous['followups']


def test_wire_compaction_preserves_every_span_character_and_original_bundle():
    from app.services.full_report.analysis_engine import _wire_evidence
    import re
    source = {'ref': 'p1:native:0', 'page': 1, 'block_id': 'p1', 'offset': 500,
              'text': '项目   本期   上期\n现金流  (100)    90\n原因主要系变化所\n  致。'}
    data = {'source_spans': [source, {**source, 'ref': 'p1:positioned:0'}]}
    before = copy.deepcopy(data); wire = _wire_evidence(data)
    assert data == before
    assert [s['ref'] for s in wire['source_spans']] == [s['ref'] for s in data['source_spans']]
    for old, new in zip(data['source_spans'], wire['source_spans']):
        assert re.sub(r'\s+', '', old['text']) == re.sub(r'\s+', '', new['text'])
        assert old['offset'] == new['offset'] and old['block_id'] == new['block_id']
    assert '(100)' in wire['source_spans'][0]['text']


@pytest.mark.parametrize('source,target,forbidden', [
    ('下年度研发投入预算拟提交董事会审议。', 'expense_not_return', '已发生'),
    ('股东因转融通原因导致较上期发生变化的问项。', 'original_explanation_not_quantification', '属于公司披露的解释'),
    ('计划聘请会计师审阅。', 'audit_not_assurance', '只限定该项审计保证'),
])
def test_boundary_does_not_mint_actual_occurrence_or_issuer_explanation(source, target, forbidden):
    d, b = draft(source, target=target)
    c, errors = validate_claim(d, b)
    assert not errors and forbidden not in c['limitations']


def test_quote_examples_are_bounded_without_removing_complete_sources():
    spans = [{'ref': 'r', 'page': 1, 'block_id': 'p1', 'text': '\n'.join(f'业务收入发生变动原因{i}。' for i in range(20))}]
    before = copy.deepcopy(spans)
    options = _quote_options(spans, patterns=['业务收入'], max_options=8)
    assert len(options) == 8 and spans == before
    assert all(locate_quote(spans[0]['text'], c['quote']) for c in options)


def test_asset_capital_and_business_aliases_refer_to_actual_statement_subjects():
    import re
    for key, text in [('M01.products', '业务边界'), ('M05.structure', '在建工程转为固定资产'),
                      ('M06.capital', '股本与股东权益')]:
        topic = next(t for t in TOPICS if f'{t.module}.{t.key}' == key)
        assert re.search(topic.pattern, text)
