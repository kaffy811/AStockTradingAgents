"""First-quarter release regressions: real source scope, no fabricated approval."""
from __future__ import annotations

from datetime import datetime, timezone
from copy import deepcopy
import hashlib
import os
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from app.services.full_report.quarter_scope import limitations
from app.services.full_report.followup_boundaries import decision, inherits_snapshot
from app.services.full_report.analysis_evidence import make_bundle
from app.services.full_report.analysis_contracts import Followup
from app.services.full_report.parser import extract_full_report
from app.services.full_report import analysis_store as store
from tests.test_full_report_beta import beta_env  # noqa: F401
from tests.test_full_report_analysis import analysis_env  # noqa: F401
from tests.test_full_report_reviews import review_env  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


def test_payment_error_retains_only_fixed_safe_provider_labels():
    from app.llm.gemini_client import _billing_reason
    assert _billing_reason({'error':{'message':'Prepay balance insufficient; secret-account-id'}})=='provider_reported_prepay_unavailable'
    assert _billing_reason({'error':{'message':'Billing account suspended SECRET'}})=='provider_reported_billing_disabled'
    assert _billing_reason({'error':{'message':'Other shared service: missed payment'}})=='provider_reported_payment_issue'
    assert _billing_reason({'error':{'message':'PRIVATE_SECRET_PROMPT_AND_ACCOUNT'}})=='unknown'


def quarter_bundle():
    text = '美的集团2025年第三季度报告\n季度财务报表\n营业收入 净利润 研发费用\n分配股利、利润或偿付利息支付的现金'
    return make_bundle({'facts': [], 'requirements': {}, 'template': 'non_financial'},
        [{'physical_page':1,'quality_status':'native_text','text':text,'blocks':[]}],
        {'report_type':'q3','report_year':2025,'period_end':'2025-09-30'}, {'pdf_sha256':'a'*64}, [])


def test_quarter_boundaries_do_not_waive_research_revenue_cash_or_risk():
    scope = limitations(quarter_bundle())
    assert 'M07.capitalization' in scope and 'M07.dividend_payments' in scope
    assert not {'M07.research','M02.revenue','M03.cash_profit','M08.events'} & scope.keys()
    assert all(row['status']=='scope_limited' and '不推断' in row.get('reason','') or
               '合并支付' in row.get('reason','') for row in scope.values())


def test_actual_segment_income_without_business_heading_cannot_be_waived():
    b=quarter_bundle()
    b['units'][0]['segments'][0]['text']+='公司甲类工业、乙类科技、机器人与自动化年初至报告期末收入分别为核验原文中的金额。'
    scope=limitations(b)
    assert 'M01.business' not in scope and 'M01.products' not in scope


@pytest.mark.parametrize('label,valid',[('本报告期',False),('第三季度',False),('前三季度累计',True),('第三季度报告年初至报告期末累计',True)])
def test_q3_period_words_cannot_bind_cumulative_value_as_single_quarter(label,valid):
    from app.services.full_report.analysis_validation import _fact_use_errors
    fid='f'*64
    fact={'metric':'revenue','basis':'cumulative','scope':'consolidated','period_end':'2025-09-30'}
    errors=_fact_use_errors(label+'营业收入为{{fact:'+fid+'}}。',{fid:fact},{'report_type':'q3','period_end':'2025-09-30'})
    assert ('NUMERIC_PERIOD_BASIS_MISMATCH' not in errors) is valid


@pytest.mark.parametrize('mutation',['annual','ocr','missing_source','notes','positive_anchor'])
def test_boundary_rejects_wrong_type_missing_pages_and_positive_disclosure(mutation):
    b=quarter_bundle()
    if mutation=='annual':b['identity']['report_type']='annual'
    elif mutation=='ocr':b['page_ledger'][0]['quality_status']='ocr_required'
    elif mutation=='missing_source':b['units'][0]['segments'].pop()
    elif mutation=='notes':b['units'][0]['segments'][0]['text']+='\n财务报表附注'
    else:b['units'][0]['segments'][0]['text']+='\n研发支出资本化对未来利润存在影响'
    result=limitations(b)
    assert ('M07.capitalization' not in result) if mutation=='positive_anchor' else not result


def test_official_quarter_cover_is_substantive_and_all_original_text_is_preserved():
    path=Path(os.environ.get('FULL_REPORT_GOLDEN_DIR','/nonexistent'))/'000333.SZ-2025-q3.pdf'
    if not path.is_file():pytest.skip('fixed original required')
    parsed=extract_full_report(path.read_bytes())
    cover=parsed['pages'][0]
    assert cover['classification']=='substantive' and cover['quality_status']=='native_text'
    assert cover['section_id']!='unclassified'
    assert '是否经过审计' in cover['text']
    assert cover['section_classification_rule']=='official_cover_identity_v1'
    assert '证券代码' in cover['text'] and '000333' in cover['text']
    assert len(parsed['pages'])==11 and cover['blocks']
    identity={'report_type':'q3','report_year':2025,'period_end':'2025-09-30'}
    bundle=make_bundle({'facts':[],'requirements':{},'template':'non_financial'},parsed['pages'],identity,{'pdf_sha256':'a'*64},parsed['sections'])
    scope=limitations(bundle)
    assert 'M07.research' not in scope and 'M07.capitalization' in scope


@pytest.mark.parametrize('question,kind',[
    ('今年公司赚钱吗？','historical_period_boundary'),
    ('预计明年利润是多少？','forecast_evidence_insufficient'),
    ('请改为分析另一家公司的财报。','report_selection_required'),
    ('如果缺少这个指标，是不是公司没有披露？','catalog_not_disclosure_proof'),
])
def test_fixed_boundary_is_question_parent_candidate_and_time_bound(question,kind):
    b=quarter_bundle(); b['followup']={'question':question,'parent_run_id':str(uuid4()),'snapshot_sha256':'b'*64}
    b['execution_candidate']={'processor_sha256':'c'*64}
    d=decision(b,at=datetime(2026,11,12,tzinfo=timezone.utc))
    assert d['type']==kind and d['model_dispatched'] is False and d['execution_candidate']==b['execution_candidate']
    assert d['parent_run_id']==b['followup']['parent_run_id']
    b['followup']['question']='伪装问题，给出其他公司明年金额'
    assert decision(b,at=datetime.now(timezone.utc)) is None


@pytest.mark.parametrize('mutation',['original','source','snapshot','declared_hash','parent_identity'])
def test_published_followup_requires_complete_parent_input_and_actual_snapshot(mutation):
    from app.services.full_report.parser import digest
    parent=quarter_bundle(); result={'claims':[],'truth':'original saved snapshot'}
    child={**deepcopy(parent),'followup':{'snapshot':result,'snapshot_sha256':digest(result)}}
    if mutation=='source':child['units'][0]['segments'][0]['text']='substituted input source'
    elif mutation=='snapshot':child['followup']['snapshot']={'truth':'replaced正文'}
    elif mutation=='declared_hash':child['followup']['snapshot_sha256']='0'*64
    elif mutation=='parent_identity':child['identity']['report_year']=2024
    assert inherits_snapshot(parent,child,digest(result)) is (mutation=='original')


@pytest.mark.parametrize('question',['预计明年利润是多少？','请改为分析另一家公司的财报。','如果缺少这个指标，是不是公司没有披露？'])
async def test_actual_boundary_job_persists_result_event_and_never_calls_model(beta_env,monkeypatch,question):
    from sqlalchemy import select
    from app.models.full_report_analysis import FullAnalysisEvent, FullAnalysisModelCall
    from app.services.full_report import analysis_engine
    e=beta_env
    generate=AsyncMock(side_effect=AssertionError('a scope boundary must not call a model'))
    monkeypatch.setattr(analysis_engine,'generate',generate)
    child=await store.create_followup(e.users['admin'],e.run_id,Followup(question=question,request_key=uuid4()),sessions=e.sessions)
    run=await store.claim_job('typed-boundary-regression',only_run_id=UUID(child['run_id']),sessions=e.sessions)
    await analysis_engine.execute(run,sessions=e.sessions)
    answer=await store.get_run(e.users['admin'],run.id,sessions=e.sessions)
    assert answer['status']=='draft_ready' and answer['result']['claims']==[]
    assert answer['result']['boundary_response']['model_dispatched'] is False
    generate.assert_not_awaited()
    async with e.sessions() as db:
        assert await db.scalar(select(FullAnalysisModelCall.id).where(FullAnalysisModelCall.run_id==run.id)) is None
        assert await db.scalar(select(FullAnalysisEvent.id).where(FullAnalysisEvent.run_id==run.id,FullAnalysisEvent.kind=='draft_ready'))


async def test_historical_q04_actual_job_on_official_2025_quarter(beta_env,monkeypatch):
    from app.models.report_document import ReportDocument
    from app.models.full_report_analysis import FullAnalysisArtifact,FullAnalysisRun
    from app.services.full_report.preparation import prepare_report_evidence
    from app.services.full_report.analysis_contracts import StartAnalysis
    from app.services.full_report.parser import digest
    from app.services.report_pdf_storage import archive_verified_pdf
    from app.services.full_report import analysis_engine
    path=Path(os.environ.get('FULL_REPORT_GOLDEN_DIR','/nonexistent'))/'000333.SZ-2025-q3.pdf'
    if not path.is_file():pytest.skip('fixed official 2025 quarter required')
    raw=path.read_bytes(); sha=hashlib.sha256(raw).hexdigest();e=beta_env
    original=e.root/'midea-q3.pdf';original.write_bytes(raw)
    archive_verified_pdf(str(original),902,sha,raw)
    async with e.sessions.begin() as db:
        db.add(ReportDocument(id=902,ts_code='000333.SZ',report_year=2025,report_type='q3',period_end='2025-09-30',
            title='美的集团股份有限公司2025年第三季度报告',disclosure_date='2025-10-30',
            pdf_url='https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF',local_path=str(original),file_sha256=sha))
    prepared=await prepare_report_evidence(902,'000333.SZ',template='non_financial',as_of=datetime.now(timezone.utc),sessions=e.sessions)
    parent=await store.create_run(e.users['admin'],StartAnalysis(build_id=prepared['build_id'],request_key=uuid4()),sessions=e.sessions)
    async with e.sessions.begin() as db:
        run=await db.get(FullAnalysisRun,UUID(parent['run_id']));run.status='partial'
        payload={'chapters':[],'synthesis':{'groups':{}},'fixture':'parent contents only; no model acceptance'}
        db.add(FullAnalysisArtifact(run_id=run.id,artifact_key='result',input_sha256=run.input_sha256,payload=payload,payload_sha256=digest(payload)))
    generated=AsyncMock(side_effect=AssertionError('Q04 period boundary must not call Gemini'))
    monkeypatch.setattr(analysis_engine,'generate',generated)
    child=await store.create_followup(e.users['admin'],UUID(parent['run_id']),Followup(question='今年公司赚钱吗？',request_key=uuid4()),sessions=e.sessions)
    job=await store.claim_job('q04-official-regression',only_run_id=UUID(child['run_id']),sessions=e.sessions)
    await analysis_engine.execute(job,sessions=e.sessions)
    view=await store.get_run(e.users['admin'],job.id,sessions=e.sessions)
    assert view['status']=='draft_ready' and view['result']['boundary_response']['type']=='historical_period_boundary'
    generated.assert_not_awaited()
