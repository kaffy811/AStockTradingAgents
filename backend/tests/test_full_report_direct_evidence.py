"""Direct original evidence is valid chapter input, never a synthesis shortcut."""
from types import SimpleNamespace
from uuid import uuid4
import pytest
from app.services.full_report import analysis_engine as engine
from app.services.full_report.analysis_contracts import DraftClaim
from app.services.full_report.analysis_evidence import make_bundle
from app.services.full_report.analysis_validation import validate_claim, table_quote_context
from app.services.full_report.content_readiness import interpretation, topical, TOPICS


def bundle(text='公司主营业务收入来源包括产品销售，产品覆盖多个经营场景。'):
    return make_bundle({'template':'non_financial','requirements':{},'facts':[]},
        [{'physical_page':1,'quality_status':'native_text','text':text,'blocks':[{'block_id':'b1','text':text}]}],
        {'ts_code':'000333.SZ','report_id':1,'report_type':'q3','period_end':'2025-09-30'},
        {'pdf_sha256':'b'*64},[])


@pytest.mark.parametrize('unknown_dep',[False,True])
async def test_chapter_can_use_new_original_without_borrowing_unrelated_unit_claim(monkeypatch,unknown_dep):
    b=bundle();run=SimpleNamespace(input_bundle=b,id=uuid4(),generation=1);calls=[]
    async def saved(*args,**kwargs):return None
    async def checkpoint(*args,**kwargs):return None
    async def support(run,key,claims,**kwargs):return claims,[]
    async def generate(run,key,messages,**kwargs):
        calls.append(key)
        return {'modules':['M01'],'claims':[{'kind':'judgment','text':'主营业务收入依赖产品销售的经营场景。',
            'reasoning':'多种产品场景可能影响收入来源的分散程度。','limitations':'但业务覆盖本身不能证明各场景均具有稳定回报。',
            'citations':[{'ref':b['units'][0]['segments'][0]['ref'],'quote':b['units'][0]['segments'][0]['text']}],
            'fact_ids':[],'depends_on':['f'*64] if unknown_dep else []}],'gaps':[]}
    monkeypatch.setattr(engine.store,'saved',saved);monkeypatch.setattr(engine.store,'checkpoint',checkpoint)
    monkeypatch.setattr(engine,'_support_review',support);monkeypatch.setattr(engine,'generate',generate)
    chapters=await engine._chapters(run,[],sessions=None);chapter=next(c for c in chapters if c['module']=='M01')
    assert calls.count('chapter:M01:repair:1')==1
    assert calls.count('chapter:M01')==1
    if unknown_dep:
        assert chapter['claims']==[] and any('UNKNOWN_DEPENDENCY' in g.get('errors',[]) for g in chapter['gaps'])
    else:
        assert chapter['claims'][0]['evidence_basis']=='direct_original_evidence'
        assert chapter['claims'][0]['depends_on']==[]


def test_concrete_limitation_variants_do_not_promote_plain_core_facts():
    base={'kind':'judgment','reasoning':'账面资产规模可能受到周转与可回收性的影响。','limitations':'资产总额无法直接体现具体项目的周转效率。'}
    assert interpretation(base)
    assert not interpretation({**base,'kind':'reported'})
    assert not interpretation({**base,'reasoning':'原文列出了资产金额。'})


def test_audit_fact_with_assurance_boundary_is_not_a_profit_interpretation():
    b=bundle('本报告未经审计。')
    claim=DraftClaim.model_validate({'kind':'reported','text':'本报告未经审计。','reasoning':'原件列明本季度报告的审计状态。',
        'limitations':'后续年度审计可能调整目前列报，不能据此认定为异常审计意见。',
        'citations':[{'ref':b['units'][0]['segments'][0]['ref'],'quote':'本报告未经审计。'}]})
    c,errors=validate_claim(claim,b);assert not errors
    c['validation']['semantic_support']='model_checked_not_human_approved'
    c['support_review']={'supported':True,'topic_support':[{'topic_id':'M09.audit','supported':True}]}
    assert topical(next(t for t in TOPICS if t.module=='M09' and t.key=='audit'),c,b)
    assert not topical(next(t for t in TOPICS if t.module=='M03' and t.key=='cash_profit'),c,b)


def test_numeric_original_narrative_is_not_mislabelled_as_machine_verified_amount():
    text='单位：人民币元\n项目  2025年  2024年\n营业收入  100  90\n公司新能源及工业技术收入为306亿元，同比增长21%。'
    b=bundle(text);span=b['units'][0]['segments'][0]
    context,error=table_quote_context({'page':1,'quote':'公司新能源及工业技术收入为306亿元，同比增长21%。'},b)
    assert context is None and error is None
    _,error=table_quote_context({'page':1,'quote':'营业收入  100'},b)
    assert error=='TABLE_QUOTE_CONTEXT_OR_COMPLETE_ROW_MISSING'


def test_model_context_compaction_keeps_claim_identity_and_source_cells():
    raw={'claim_id':'a'*64,'text':'事实说明','citations':[{'ref':'p1','quote':'原件说明文字'}],
         'fact_ids':['b'*64],'validation':{'private_geometry':'not-needed-for-model'},'evidence':[{'large':'duplicate'}]}
    view=engine._model_claim(raw)
    assert view['claim_id']==raw['claim_id'] and view['citations']==raw['citations'] and view['fact_ids']==raw['fact_ids']
    assert 'validation' not in view and 'evidence' not in view
    assert 'evidence' in raw


def test_targeted_quarter_context_does_not_expand_the_annual_report_prompt():
    b=bundle();b['identity']['report_type']='annual'
    spans,facts=engine._chapter_evidence(b,'M01',[])
    assert spans==[] and facts==[]


def test_generic_validation_replacement_cannot_satisfy_substantive_content():
    from app.services.full_report.analysis_validation import _COVERAGE_LIMIT
    c={'kind':'judgment','reasoning':'资产结构变化可能影响经营周转与回收风险。',
       'limitations':_COVERAGE_LIMIT,'validation':{'limitations_policy':'coverage_pending'}}
    assert not interpretation(c)
    c['validation']['limitations_policy']='model_checked'
    assert not interpretation(c)
