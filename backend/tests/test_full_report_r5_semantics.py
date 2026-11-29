"""Real-source comparisons and disclosure-granularity regressions."""
from __future__ import annotations

import pytest

from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_validation import validate_claim
from app.services.full_report.content_readiness import TOPICS, reported_accounting_comparison
from app.services.full_report.evidence_granularity import granularity_errors
from tests.test_full_report_research_cells import original_bundle  # noqa: F401


@pytest.mark.parametrize('text,kind', [
    ('不同客群与业务线在资产回收表现上存在分化。', 'judgment'),
    ('投资净额转正主要受金融投资资产赎回及组合配置变动驱动。', 'judgment'),
    ('购建长期资产体现持续的产业资本扩建。', 'judgment'),
    ('不能认定金融资产赎回，但本期实际发生金融资产赎回。', 'judgment'),
])
def test_aggregate_row_cannot_supply_granular_occurrence(text, kind):
    assert granularity_errors(text, ['投资活动产生的现金流量净额主要系收回投资收到的现金增加所致。'], kind=kind)


@pytest.mark.parametrize('text,kind', [
    ('不能据此断言金融资产赎回。', 'judgment'),
    ('没有证据证明不同客群回收表现分化。', 'judgment'),
    ('若出现产能扩张，则后续折旧负担可能增加。', 'hypothesis'),
    ('购建现金支出不能等同于产能扩建。', 'judgment'),
])
def test_denial_and_conditional_scenarios_do_not_assert_occurrence(text, kind):
    assert not granularity_errors(text, ['购建长期资产支付的现金。'], kind=kind)


def make_comparison(b, metric, *, kind='judgment'):
    facts = [f for f in b['facts'].values() if f['metric'] == metric]
    current = next(f for f in facts if f['period_end'] == '2025-09-30')
    prior = next(f for f in facts if f['period_end'] != '2025-09-30')
    origin = b['fact_provenance'][current['evidence'][0]['evidence_id']]
    label = origin['raw_label']
    segment = next(s for u in b['units'] for s in u['segments'] if s['source_channel']=='native'
                   and s['page']==current['evidence'][0]['page_start'] and label.replace(' ', '') in s['text'].replace(' ', ''))
    line = next(line for line in segment['text'].splitlines() if label.replace(' ', '') in line.replace(' ', ''))
    names = {'operating_cashflow': '经营现金流', 'parent_equity': '归母权益', 'total_revenue': '营业总收入'}
    name=names[metric]
    text = name+'本期{{fact:'+current['fact_id']+'}}，'+('上年度末' if current['basis']=='point_in_time' else '上年同期')+'{{fact:'+prior['fact_id']+'}}。'
    return DraftClaim(kind=kind,text=text,reasoning='该项变化反映了所引同口径财务数据的变动。',
                      limitations='不能单凭数值变动认定具体业务原因。',
                      citations=[{'ref':segment['ref'],'quote':line.strip()}],
                      fact_ids=[current['fact_id'],prior['fact_id']],
                      evidence_boundary={'scope':'cited_evidence_only','target':'comparison_not_cause','source_refs':[segment['ref']]})


@pytest.mark.parametrize('metric', ['operating_cashflow','parent_equity'])
def test_actual_cash_flow_and_opening_equity_have_bound_comparison_scopes(original_bundle, metric):
    b,_=original_bundle
    claim, errors=validate_claim(make_comparison(b,metric),b)
    assert not errors and claim
    assert claim['validation']['limitations_policy']=='source_bound'
    assert '同比' not in claim['limitations']  # The opening-equity comparison is not year-on-year.


def test_total_revenue_reported_accounting_explanation_keeps_its_type(original_bundle):
    b,_=original_bundle
    d=make_comparison(b,'total_revenue',kind='reported')
    d=d.model_copy(update={'reasoning':'营业总收入独立列示并包含营业收入、利息收入及手续费佣金收入，不能用营业收入直接替代营业总收入。'})
    c,errors=validate_claim(d,b)
    assert not errors and c['kind']=='reported'
    t=next(t for t in TOPICS if t.module=='M02' and t.key=='total_revenue')
    assert reported_accounting_comparison(t,c,b)
    assert any(e.get('statement_parent_fact_id') for e in c['evidence'])
    assert not reported_accounting_comparison(next(t for t in TOPICS if t.key=='drivers'),c,b)
    assert not reported_accounting_comparison(t,{**c,'reasoning':'原表列出了两个金额。'},b)


def test_comparison_scope_cannot_use_an_unrelated_quoted_metric(original_bundle):
    b,_=original_bundle
    d=make_comparison(b,'operating_cashflow')
    other=make_comparison(b,'parent_equity')
    bad=d.model_copy(update={'citations':other.citations,'evidence_boundary':other.evidence_boundary})
    c,errors=validate_claim(bad,b)
    assert c is None and 'INFERENCE_BOUNDARY_COMPARISON_QUOTED_METRIC_MISMATCH' in errors
