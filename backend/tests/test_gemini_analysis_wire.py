"""Gemini wire dialect and local assurance stay separate; no live requests."""
from datetime import date
from decimal import Decimal
import pytest
from pydantic import BaseModel, Field, ValidationError
from app.llm.gemini_client import analysis_wire_schema
from app.services.full_report.analysis_contracts import SupportReview, UnitDraft, SynthesisDraft
from app.services.full_report.formulas import calculate
from app.services.report_fact_publication import ReportFact, EvidenceRow

@pytest.mark.parametrize('model',[SupportReview,UnitDraft,SynthesisDraft])
def test_wire_dialect_keeps_types_references_and_object_closure(model):
    original=model.model_json_schema();wire=analysis_wire_schema(model)
    def check(schema):
        if not isinstance(schema,dict):return
        assert not {'pattern','minLength','maxLength','default','minItems','maxItems','minimum','maximum'} & schema.keys()
        if schema.get('type')=='object':assert schema['additionalProperties'] is False
        for key,value in schema.items():
            if key in {'properties','$defs','definitions'}:
                for child in value.values():check(child)
            elif isinstance(value,dict):check(value)
            elif isinstance(value,list):
                for child in value:check(child)
    check(wire)
    assert wire['type']==original['type']=='object' and wire['required']==original['required']
    assert model.model_json_schema()==original

def test_schema_projection_does_not_drop_a_field_named_like_a_validation_keyword():
    class NamedFields(BaseModel):
        pattern: str=Field(min_length=3)
        default: str
    wire=analysis_wire_schema(NamedFields)
    assert set(wire['properties'])=={'pattern','default'}
    assert 'minLength' not in wire['properties']['pattern']

@pytest.mark.parametrize('claim,topic',[('bad-id','M02.revenue'),('a'*64,'M02.revenue<script>')])
def test_local_support_contract_still_rejects_invalid_identity(claim,topic):
    with pytest.raises(ValidationError):
        SupportReview.model_validate({'decisions':[{'claim_id':claim,'supported':True,'reason':'原文支持',
             'topic_support':[{'topic_id':topic,'supported':True,'reason':'原文支持'}]}]})

def test_local_claim_text_limit_remains_enforced_after_wire_projection():
    from app.services.full_report.analysis_contracts import DraftClaim
    with pytest.raises(ValidationError):
        DraftClaim.model_validate({'kind':'reported','text':'甲'*801,'reasoning':'','limitations':'限制',
             'citations':[{'ref':'p1:native-text:0','quote':'原文连续引用'}]})

def test_cash_ratios_distinguish_parent_attribution_and_consolidated_profit():
    def fact(metric,value,code):
        row=EvidenceRow(evidence_id=code*64,report_id=22842,report_type='q3',metric=metric,chunk_id='page2',
            row_index=1,line_index=1,pdf_sha256='b'*64,extraction_version='test',column_index=1,page_start=2,
            raw_value=value,raw_unit='元',period_start=date(2025,1,1),period_end=date(2025,9,30))
        return ReportFact(fact_id=code*64,ts_code='000333.SZ',metric=metric,period_start=date(2025,1,1),
             period_end=date(2025,9,30),basis='cumulative',scope='consolidated',currency='CNY',unit='CNY',
             value=Decimal(value),evidence=(row,))
    cash,parent,total=fact('operating_cashflow','200','a'),fact('parent_net_profit','90','c'),fact('net_profit','100','d')
    cross=calculate('operating_cash_conversion',(cash,parent),template='non_financial')
    same=calculate('consolidated_operating_cash_conversion',(cash,total),template='non_financial')
    assert cross['value_decimal']=='2.222222' and same['value_decimal']=='2.000000'
    assert cross['ratio_definition']['denominator_profit_attribution']=='parent_shareholders'
    assert same['ratio_definition']['denominator_profit_attribution']=='consolidated_total'
    assert '不是经营现金流/合并净利润' in cross['ratio_definition']['interpretation_limit']
    with pytest.raises(ValueError,match='FORMULA_NOT_APPLICABLE'):
        calculate('consolidated_operating_cash_conversion',(cash,parent),template='non_financial')


def test_rejection_diagnostic_never_retains_provider_body_or_reflected_secrets():
    from app.llm.gemini_client import _schema_rejection
    secret = 'sensitive-key-and-user@example.test'
    label = _schema_rejection({'error': {'message': 'Invalid schema pattern '+secret}})
    assert label == 'provider_reported_pattern_rejection' and secret not in label
    assert _schema_rejection({'message': secret}) == 'invalid_request_unknown'


def test_local_array_bounds_remain_after_wire_projection():
    decision={'claim_id':'a'*64,'supported':True,'reason':'原文支持','topic_support':[]}
    with pytest.raises(ValidationError):SupportReview.model_validate({'decisions':[decision]*17})
    class Bounded(BaseModel):
        amount: int=Field(ge=1,le=10)
    wire=analysis_wire_schema(Bounded)
    assert 'minimum' not in wire['properties']['amount'] and 'maximum' not in wire['properties']['amount']
    with pytest.raises(ValidationError):Bounded.model_validate({'amount':0})


def test_security_class_is_not_changed_to_chinese_rank_in_a_sourced_claim():
    from app.services.full_report.analysis_evidence import make_bundle
    from app.services.full_report.analysis_contracts import DraftClaim
    from app.services.full_report.analysis_validation import validate_claim, asserts_unverified_absence
    text='公司本报告期没有发生募集资金使用，涉及的股票类别为A股。'
    bundle=make_bundle({'template':'non_financial','requirements':{},'facts':[]},
         [{'physical_page':1,'quality_status':'native_text','text':text,'blocks':[{'block_id':'b1','text':text}]}],
         {'ts_code':'000333.SZ','report_id':22842,'period_end':'2025-09-30'},{'pdf_sha256':'b'*64},[])
    row={'kind':'reported','text':'公司甲股未发生募集资金使用。','reasoning':'引用原文说明募集资金使用情况。',
         'limitations':'仅涉及所述股票类别。','citations':[{'ref':bundle['units'][0]['segments'][0]['ref'],'quote':text}]}
    assert 'SECURITY_CLASS_TERM_MISMATCH' in validate_claim(DraftClaim.model_validate(row),bundle)[1]
    row['text']='公司A股未发生募集资金使用。'
    assert validate_claim(DraftClaim.model_validate(row),bundle)[0] is not None
    assert asserts_unverified_absence('未列明分红资金的拆分。')
    assert not asserts_unverified_absence('不能据此推断本报告未列明分红资金的拆分。')
    assert asserts_unverified_absence('不能据此推断本报告未列明研发费用。公司未披露分红计划。')
