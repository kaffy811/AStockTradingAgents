"""Actual failed explanations and their evidence-bound positive counterparts."""
from __future__ import annotations

import copy
import pytest

from app.services.full_report.cash_audit_semantics import cash_audit_errors
from app.services.full_report.evidence_granularity import granularity_errors
from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_validation import validate_claim, VALIDATOR_VERSION
from app.services.full_report.content_readiness import TOPICS, topical, interpretation, topic_diagnostics
from tests.test_full_report_research_cells import original_bundle  # noqa: F401

CASH_ROWS = ['经营活动产生的现金流量净额 57,066,085 60,263,681', '净利润 43,261,227 37,824,133']
CAUSE = '经营活动现金流高于合并净利润，主要源于权责发生制下的折旧摊销、营运资本变动及非付现成本等跨期收付时间差，反映日常经营回款转化为当期净现金流的基础较为稳固。'
SCOPE = '经营活动产生的现金流量净额同比收缩，而归母净利润增长。两者走势分化，除经营收付与结算周期差异外，亦包含合并整体与归母权益口径归属划分的结构性区别。'
AUDIT = '公司第三季度报告未经审计。'


@pytest.mark.parametrize('text,quotes,error', [
    (CAUSE, CASH_ROWS, 'CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
    (CAUSE, CASH_ROWS, 'CASH_AMOUNTS_NOT_COLLECTION_QUALITY_PROOF'),
    (SCOPE, CASH_ROWS, 'ATTRIBUTION_SCOPE_NOT_TREND_CAUSE'),
    ('经营现金与净利润走势分化，体现出存货或采购结算节拍对即期现金沉淀的影响。', CASH_ROWS, 'CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
    ('经营活动净现金流为正，主营业务具备持续产生现金流的基础能力。', CASH_ROWS, 'CASH_AMOUNTS_NOT_COLLECTION_QUALITY_PROOF'),
    ('本报告未经审计，外部机构未出具审阅或审计报告。', [AUDIT], 'UNAUDITED_NOT_REVIEW_STATUS_PROOF'),
    ('本报告未经审阅。', ['未经审计不等于未经审阅。'], 'UNAUDITED_NOT_REVIEW_STATUS_PROOF'),
    ('权益净额在扣减股票回购及股利等事项影响后保持增长。', ['归属于母公司股东权益合计 220559233 216750057'], 'EQUITY_BALANCES_NOT_MOVEMENT_RECONCILIATION'),
    ('权益净额增长形成资本缓冲垫，支撑整体资产负债结构的稳健性。', ['归属于母公司股东权益合计 220559233 216750057'], 'CAPITAL_BALANCE_NOT_SOLVENCY_QUALITY_PROOF'),
    ('经营现金与净利润之间不能认定有折旧因素，但差额主要源于折旧。', CASH_ROWS, 'CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
])
def test_real_explanations_need_more_than_two_amounts(text, quotes, error):
    assert error in cash_audit_errors(text, quotes, kind='judgment')


@pytest.mark.parametrize('text,quotes,kind', [
    ('本报告未经审计，不能据此推断未经审阅。', [AUDIT], 'judgment'),
    ('公司第三季度报告未经审阅。', ['公司第三季度报告未经审阅。'], 'reported'),
    ('合并经营现金流与归母净利润范围不同，不能把口径差异作为同比背离的原因。', CASH_ROWS, 'judgment'),
    ('经营现金流高于合并净利润，但不足以证明回款基础稳固。', CASH_ROWS, 'judgment'),
    ('经营现金流高于净利润，仍需核验现金流的持续性。', CASH_ROWS, 'judgment'),
    ('若折旧增加导致经营现金与净利润差异，则需检查实际现金流调节表。', CASH_ROWS, 'hypothesis'),
    ('经营现金与净利润的差额主要源于折旧。', ['将净利润调节为经营活动现金流：本期差额主要源于折旧。'], 'issuer_explanation'),
    ('权益扣减回购及股利后发生变化。', ['所有者权益变动表：本期增减变动包括回购和股利分配。'], 'reported'),
    ('权益增长不能证明资本结构稳健或存在资本缓冲垫。', ['所有者权益合计'], 'judgment'),
    ('经营现金流量净额较同期下降。净利润同比增加。', CASH_ROWS, 'judgment'),
])
def test_actual_source_explanations_and_limits_remain_reviewable(text, quotes, kind):
    assert not cash_audit_errors(text, quotes, kind=kind)


@pytest.mark.parametrize('text,error', [
    ('投资活动转正体现理财产品或金融资产配置到期回笼节奏。', 'AGGREGATE_INVESTMENT_NOT_ASSET_CLASS_PROOF'),
    ('偿债现金净流出直接反映报告期内主动优化债务存量与期限结构的结果。', 'DEBT_PAYMENT_NOT_MANAGEMENT_INTENT_PROOF'),
    ('公司偿还到期债务的支出规模扩大。', 'DEBT_REPAYMENT_NOT_MATURITY_PROOF'),
])
def test_real_m04_reasoning_is_checked_too(text, error):
    assert error in granularity_errors(text, ['主要系收回投资收到的现金增加所致。主要系偿还债务支付的现金增加所致。'], kind='issuer_explanation')


def test_explicit_asset_and_debt_intent_sources_are_not_suppressed():
    assert not granularity_errors('金融资产配置到期回笼影响现金。', ['本期金融资产到期回笼。'], kind='issuer_explanation')
    assert not granularity_errors('公司主动优化债务期限结构。', ['公司主动优化债务期限结构。'], kind='issuer_explanation')
    assert not granularity_errors('公司偿还到期债务。', ['本期到期债务已经偿还。'], kind='reported')
    assert not granularity_errors('不能据此认定公司主动优化债务期限结构。', ['偿还债务支付的现金。'], kind='judgment')


@pytest.mark.parametrize('reasoning', [CAUSE, '经营现金与净利润走势分化，体现出采购结算节拍对现金沉淀的影响。'])
def test_shared_validator_rejects_reasoning_despite_safe_limit(reasoning):
    source = '公司经营活动现金流与净利润的比较。'
    b = {'identity': {}, 'facts': {}, 'binding': {'pdf_sha256':'b'*64},
         'units':[{'segments':[{'ref':'p1','text':source,'page':1,'block_id':'p1'}]}]}
    d = DraftClaim(kind='judgment',text='现金与利润存在差异。',reasoning=reasoning,
                   limitations='但不能由两行金额保证未来回款。',citations=[{'ref':'p1','quote':source}])
    c, errors = validate_claim(d,b)
    assert c is None and 'CASH_PROFIT_CAUSE_NOT_DISCLOSED' in errors


def checked_claim(*, kind='judgment', text='', reasoning='', quote='', topic='M02.profit'):
    return {'claim_id':'c'*64,'kind':kind,'text':text,'reasoning':reasoning,
            'limitations':'不能由该项变化认定其他未披露的原因。','fact_ids':[],
            'evidence_boundary':{'scope':'cited_evidence_only','target':'original_explanation_not_quantification','source_refs':['p1']},
            'evidence':[{'ref':'p1','pdf_sha256':'b'*64,'quote':quote}],
            'validation':{'validator_version':VALIDATOR_VERSION,'references':'passed',
                          'numbers':'bound_to_machine_verified_facts','semantic_support':'model_checked_not_human_approved',
                          'limitations_policy':'source_bound'},
            'support_review':{'supported':True,'topic_support':[{'topic_id':topic,'supported':True}]}}


@pytest.mark.parametrize('reasoning', [
    '营业规模扩张覆盖成本增量，推动利润同向增长。',
    '公司在指标变动说明中给出了直接驱动动因解释。',
    '结合已披露的业务变化，综合判断经营规模扩张但不代表利润率改善。',
    '报表未经审计且存在计提变动，提示投资者关注核验局限。',
])
def test_grounded_accounting_and_risk_relations_are_recognized(reasoning):
    assert interpretation(checked_claim(reasoning=reasoning))
    assert not interpretation(checked_claim(kind='reported',reasoning=reasoning))
    assert not interpretation(checked_claim(reasoning='原表列示了这些金额。'))


def test_issuer_loss_explanation_keeps_kind_and_can_support_estimate_topic():
    topic=next(t for t in TOPICS if t.module=='M03' and t.key=='estimates')
    c=checked_claim(kind='issuer_explanation',text='资产减值损失增加影响营业利润。',
                    reasoning='公司直接解释存货跌价损失增加形成资产减值影响。',
                    quote='资产减值损失增加主要系存货跌价损失增加所致。',topic='M03.estimates')
    b={'binding':{'pdf_sha256':'b'*64},'facts':{}}
    assert topical(topic,c,b) and c['kind']=='issuer_explanation'
    assert not topical(topic,{**c,'kind':'reported'},b)
    assert not topical(topic,{**c,'evidence':[{**c['evidence'][0],'quote':'资产减值损失有所增加。'}]},b)
    cash=next(t for t in TOPICS if t.module=='M03' and t.key=='cash_profit')
    assert not topical(cash,c,b)


def test_capital_event_period_may_be_located_in_its_original_quote():
    t=next(t for t in TOPICS if t.module=='M08')
    c=checked_claim(kind='issuer_explanation',text='公司说明库存股增加主要系股票回购。',
                    reasoning='回购专户反映公司股份回购事项。',
                    quote='公司回购专用账户在报告期末持有公司股份。',topic='M08.events')
    b={'binding':{'pdf_sha256':'b'*64},'facts':{}}
    assert topical(t,c,b)
    bad={**c,'evidence':[{**c['evidence'][0],'quote':'公司回购专用证券账户持股情况。'}]}
    assert not topical(t,bad,b)
    assert 'event_period_bound' in topic_diagnostics(t,bad,b)['failed_components']
    assert not topical(t,{**c,'validation':{**c['validation'],'references':'failed'}},b)


def _actual_failures():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).parent/'fixtures/full_report_causal_failures_569a.json').read_text())['items']


@pytest.mark.parametrize('case', _actual_failures(), ids=lambda c:c['original_claim_id'][:8])
def test_actual_retained_body_and_reasoning_rejected_with_original_quotes(case):
    d=case['draft'];quotes=[c['quote'] for c in d['citations']]
    errors=cash_audit_errors(d['text']+d['reasoning'],quotes,kind=d['kind'])
    errors+=granularity_errors(d['text']+d['reasoning'],quotes,kind=d['kind'])
    assert set(case['expected_rejection_codes'])<=set(errors)


@pytest.mark.parametrize('text,quote', [
    ('公司从传统单一业务转型为多业务集团。', '公司披露多个业务收入。'),
    ('利息与佣金收入说明公司具备金融牌照。', '营业总收入包含利息收入与手续费佣金收入。'),
])
def test_history_and_licenses_need_original_evidence(text,quote):
    assert granularity_errors(text,[quote],kind='judgment')
    assert not granularity_errors('不能据此认定'+text,[quote],kind='judgment')
    assert not granularity_errors(text,[text],kind='issuer_explanation')




def _grounded_cases():
    import json
    from pathlib import Path
    return json.loads((Path(__file__).parent/'fixtures/full_report_causal_failures_569a.json').read_text())['grounded_eligibility_cases']


@pytest.mark.parametrize('case', _grounded_cases(), ids=lambda c:c['topic_id'])
def test_actual_original_bound_false_gaps_without_relabeling(original_bundle,case):
    # Revalidate bytes and facts against the actual official PDF. The prior
    # support verdict is test input only, never a new model execution receipt.
    b,_=original_bundle
    import json
    from pathlib import Path
    fixture=json.loads((Path(__file__).parent/'fixtures/full_report_causal_failures_569a.json').read_text())
    actual=fixture['actual_dependency']['claim']
    dependencies={actual['claim_id']:actual}
    claim,errors=validate_claim(DraftClaim.model_validate(case['draft']),b,dependencies=dependencies)
    assert not errors and claim
    assert claim['kind']==case['draft']['kind']
    claim['support_review']=case['previous_support_review']
    claim['validation']['semantic_support']='model_checked_not_human_approved'
    topic=next(t for t in TOPICS if f'{t.module}.{t.key}'==case['topic_id'])
    assert topical(topic,claim,b)
    wrong=copy.deepcopy(claim);wrong['evidence'][0]['pdf_sha256']='a'*64
    assert not topical(topic,wrong,b)


@pytest.mark.parametrize('case', _actual_failures(), ids=lambda c:c['original_claim_id'][:8])
def test_actual_failed_claims_rejected_by_shared_validator_with_official_pdf(original_bundle,case):
    b,_=original_bundle
    claim,errors=validate_claim(DraftClaim.model_validate(case['draft']),b)
    assert claim is None
    assert set(case['expected_rejection_codes'])<=set(errors)


@pytest.mark.parametrize('text,error', [
    ('经营现金与净利润不能简单等同但差额主要源于折旧。','CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
    ('不能仅据未经审计判断但本报告未经审阅。','UNAUDITED_NOT_REVIEW_STATUS_PROOF'),
    ('经营现金与净利润的差额得益于折旧摊销和营运资本变动。','CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
    ('权益增长不能证明稳健但资本结构稳健。','CAPITAL_BALANCE_NOT_SOLVENCY_QUALITY_PROOF'),
])
def test_negation_does_not_escape_its_contrast_scope(text,error):
    assert error in cash_audit_errors(text,CASH_ROWS+[AUDIT],kind='judgment')


@pytest.mark.parametrize('text,kind,blocked', [
    ('若理财产品到期回笼，则需核验明细。','hypothesis',False),
    ('不能直接认定但投资活动转正体现理财产品到期回笼。','judgment',True),
    ('不能直接认定然而公司主动优化债务期限结构。','judgment',True),
    ('若出现产能扩张，则需另行核验用途。','hypothesis',False),
])
def test_granularity_hypotheses_and_contrasts_keep_local_scope(text,kind,blocked):
    assert bool(granularity_errors(text,['收回投资收到的现金。'],kind=kind)) is blocked


@pytest.mark.parametrize('source', [
    '公司没有主动优化债务期限结构。',
    '如果公司主动优化债务期限结构则可能改变融资成本。',
    '公司计划主动优化债务期限结构。',
])
def test_denied_or_conditional_intent_mention_cannot_support_occurrence(source):
    assert 'DEBT_PAYMENT_NOT_MANAGEMENT_INTENT_PROOF' in granularity_errors(
        '公司主动优化债务期限结构。',[source],kind='issuer_explanation')


def test_denied_source_intent_rejected_at_shared_validator():
    quote='公司没有主动优化债务期限结构。'
    b={'identity':{},'facts':{},'binding':{'pdf_sha256':'b'*64},
       'units':[{'segments':[{'ref':'p1','text':quote,'page':1,'block_id':'p1'}]}]}
    d=DraftClaim(kind='issuer_explanation',text='公司主动优化债务期限结构。',
                 reasoning='该调整反映融资安排变化。',limitations='不能据此保证未来偿债能力。',
                 citations=[{'ref':'p1','quote':quote}])
    c,errors=validate_claim(d,b)
    assert c is None and 'DEBT_PAYMENT_NOT_MANAGEMENT_INTENT_PROOF' in errors


@pytest.mark.parametrize('text,quotes,error', [
    ('本报告没有由外部机构出具审阅报告。',[AUDIT],'UNAUDITED_NOT_REVIEW_STATUS_PROOF'),
    ('经营现金与净利润差额主要源于折旧。',['经营现金与净利润差额不能归于折旧。'],'CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
    ('经营现金与净利润差额主要源于折旧。',['如果经营现金与净利润差额源于折旧则需验证。'],'CASH_PROFIT_CAUSE_NOT_DISCLOSED'),
])
def test_review_paraphrase_and_denied_source_cause(text,quotes,error):
    assert error in cash_audit_errors(text,quotes,kind='judgment')
