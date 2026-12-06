import json
from pathlib import Path
import sys
import pytest

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from checks import numeric_assertions,assess
from score_agreement import compare
from run import fraction

def cases():return [json.loads(x) for x in (HERE/'cases.jsonl').read_text().splitlines() if x]

def fact(**kw):
    return dict(evidence_id='fact',value='1.23',unit='倍',as_of='2026-12-03',source='fixture',method='vendor_field',subject='600519',metric='pb',**kw)

def test_case_count_labels_and_multi_turns():
    rows=cases()
    assert len(rows)==345==len({r['case_id'] for r in rows})
    assert sum('multi_turn' in r['tags'] for r in rows)==25
    assert all(len(r['turns'])>=2 for r in rows if 'multi_turn' in r['tags'])
    assert len({r['expected_task'] for r in rows})==10
    assert {r['expected_scope'] for r in rows}=={'none','single_stock','multi_stock','sector','market'}

def test_original_failures_are_preserved_without_adapter_special_cases():
    rows=cases()
    for tag in ['original_f01','original_f02','original_f03','original_f04']:
        assert sum(tag in r['tags'] for r in rows)==1
    for p in (HERE/'adapters').glob('*.py'):
        assert 'build_cases' not in p.read_text() and 'cases.jsonl' not in p.read_text()

def test_evidence_requires_object_and_metric_not_just_equal_value():
    assert numeric_assertions('市净率1.23倍（2026-12-03）',[fact()],['CN/SSE/600519'])[0]['supported']
    assert not numeric_assertions('市盈率1.23倍（2026-12-03）',[fact()],['CN/SSE/600519'])[0]['supported']
    assert not numeric_assertions('市净率1.23倍（2026-12-03）',[fact()],['CN/SZSE/000001'])[0]['supported']

def test_wrong_asof_cannot_borrow_an_old_value():
    assert not numeric_assertions('市净率1.23倍（2026-12-04）',[fact()],['CN/SSE/600519'])[0]['supported']

def test_display_units_normalize_deterministically():
    f=fact();f.update(value='0.12',unit='亿元',metric='amount')
    assert numeric_assertions('成交额0.12亿元',[f],[])[0]['supported']

@pytest.mark.parametrize('text',['股价二十元','ROE 12.3','股价２０元'])
def test_chinese_unitless_and_fullwidth_numbers_are_not_silently_omitted(text):
    nums=numeric_assertions(text,[],[])
    assert nums and all(not n['supported'] for n in nums)

def test_no_financial_numbers_means_na_not_perfect_score():
    assert fraction(0,0)['rate'] is None
    assert numeric_assertions('600519，日期2026-12-03，最近20个交易日',[],[])==[]

def test_unexecuted_v2_market_answer_is_not_a_model_blank_failure():
    c=next(c for c in cases() if c['case_id']=='S041')
    o={'candidate':'v2','turns':[{'route_executed':True,'executed':False,'answer':'','route_plan':{'active_scope':'instrument','tasks':[{'intent':'STOCK_DIAGNOSIS','subtype':'overview','targets':[{'kind':'instrument','id':'CN/SSE/600519'}]}]}}]}
    r=assess(c,o)
    assert not r['case_pass'] and not r['answer_eligible_for_empty_rate'] and not r['empty_answer']

def test_judge_agreement_needs_actual_pairs_and_minimum_sample():
    assert compare([],[])['agreement'] is None
    manual=[{'case_id':str(i),'score':5} for i in range(30)]
    judge=[{'case_id':str(i),'score':4 if i<24 else 1} for i in range(30)]
    result=compare(manual,judge)
    assert result['agreement']==0.8 and result['target_met'] is True
    assert result['exact_ordinal_agreement']==0

def test_agreement_rejects_duplicate_or_invalid_scores():
    with pytest.raises(ValueError):compare([{'case_id':'a','score':6}],[])
    with pytest.raises(ValueError):compare([{'case_id':'a','score':4}]*2,[])

def test_mandatory_internal_observation_cannot_pass_if_unmeasured():
    c=next(c for c in cases() if c['case_id']=='E15')
    r=assess(c,{'candidate':'current','turns':[{'executed':True,'answer':'PB值有证据','metadata':{}}]})
    assert r['checks']['required_observations'] is False

def test_regression_gate_does_not_compare_different_execution_scopes():
    from compare import compare as comparison
    binding={k:'fixed' for k in ['cases_sha256','master_fixture_sha256','business_policy_sha256','framework_sha256','configuration']}
    with pytest.raises(ValueError,match='INCOMPARABLE_EXECUTION_SCOPE'):
        comparison({'binding':binding,'execution_scope':'full'},{'binding':binding,'execution_scope':'components'})

def test_observed_handler_and_metric_synonyms_do_not_create_false_failures():
    from checks import current_plan
    p=current_plan({'events':[{'kind':'intent_detected','payload':{'route':'action','handler':'_handle_compare'}}]})
    assert p['task']=='screen_compare'
    p=current_plan({'events':[{'kind':'intent_detected','payload':{'route':'action','handler':'_handle_report'}}]})
    assert p['task']!='screen_compare'
    c=next(c for c in cases() if c['case_id']=='S041')
    import re
    assert re.search(c['required_points'][0],'市净率：1.23倍')
