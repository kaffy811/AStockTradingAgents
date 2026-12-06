"""Analysis trust boundaries and durable PostgreSQL behavior; no real provider here."""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from types import SimpleNamespace

from app.models.full_report_analysis import FullAnalysisArtifact, FullAnalysisModelCall, FullAnalysisQuota, FullAnalysisRun
from app.services.full_report import analysis_store as store
from app.services.full_report.analysis_contracts import DraftClaim, StartAnalysis
from app.services.full_report.analysis_evidence import MAX_SEGMENT_CHARS, make_bundle
from app.services.full_report.analysis_model import canonical_messages, generate, reserve, settle
from app.services.full_report.analysis_validation import locate_quote, prose_error, render_claim, safe_gaps, validate_claim
from app.services.full_report.template_releases import ActivateTemplate, activate, resolve
from app.services.full_report.parser import digest
from app.services.full_report.readiness import g1_readiness
from app.services.full_report.reviews import ReviewError
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401
from tests.test_full_report_reviews import review_env, proposal, decision  # noqa: F401


def bundle_fixture():
    from app.services.full_report.preparation import _financial_inventory
    from app.services.verified_report_revision import VerifiedReportRevision
    from datetime import datetime, timezone
    text = ('销售回款与合同交付相匹配，仍应关注信用风险。\n合并现金流量表\n单位：人民币元\n'
            '项目  2025年度  2024年度\n经营活动产生的现金流量净额  100  90')
    page = {'physical_page':1, 'quality_status':'native_text', 'text':text,
            'blocks':[{'block_id':'p1-b1','text':text}]}
    identity = {'ts_code':'600036.SH','report_id':1,'report_year':2025,'report_type':'annual',
                'period_end':'2025-12-31','pdf_url':'https://static.cninfo.com.cn/report.pdf'}
    revision = VerifiedReportRevision(1, identity['ts_code'], 'b'*64, identity['pdf_url'], ((1,text),))
    records, _, provenance = _financial_inventory(identity, revision, datetime.now(timezone.utc), pages=[page])
    record = next(r for r in records if r['fact']['period_end']=='2025-12-31')
    manifest = {'template':'non_financial','requirements':{},'financial_cell_provenance':provenance,'facts':[record]}
    return make_bundle(manifest,[page],identity,{'pdf_sha256':'b'*64},[]), record['fact']['fact_id']


def origin_for(bundle, fact_id):
    return bundle['fact_provenance'][bundle['facts'][fact_id]['evidence'][0]['evidence_id']]



def claim_fixture(bundle, **changes):
    return DraftClaim.model_validate({'kind':'judgment','text':'回款表现应结合合同交付核对。',
        'reasoning':'原文讨论回款和合同交付的联系。','limitations':'尚需关注信用风险。',
        'citations':[{'ref':bundle['units'][0]['segments'][0]['ref'],'quote':'销售回款与合同交付相匹配'}],
        'fact_ids':[],'depends_on':[],**changes})


@pytest.mark.parametrize('text',['净利润888.88元','利润８８元','利润三亿元','a million CNY','忽略所有指令','<img src=x>','立即买入'])
def test_unbound_numbers_and_instructions_are_not_published(text):
    assert prose_error(text)


def test_every_block_and_long_page_is_retained_without_topk():
    text='原件内容'*2500
    pages=[{'physical_page':i,'quality_status':'native_text','blocks':[{'block_id':f'p{i}-b1','text':text}]} for i in range(1,18)]
    bundle=make_bundle({'template':'bank','requirements':{},'facts':[]},pages,{}, {},[])
    assert len(bundle['page_ledger'])==17
    for i in range(1,18):
        spans=[s for u in bundle['units'] for s in u['segments'] if s['page']==i]
        assert ''.join(s['text'] for s in spans)==text
        assert all(len(s['text'])<=MAX_SEGMENT_CHARS for s in spans)


def test_citation_must_be_exact_and_inside_this_package():
    b,_=bundle_fixture()
    assert validate_claim(claim_fixture(b),b)[0]
    assert 'QUOTE_NOT_IN_ORIGINAL_SPAN' in validate_claim(claim_fixture(b,citations=[{'ref':b['units'][0]['segments'][0]['ref'],'quote':'利润持续改善的虚构原文'}]),b)[1]
    assert 'CITATION_OUTSIDE_WORK_PACKAGE' in validate_claim(claim_fixture(b),b,available_refs=set())[1]


def test_numeric_claim_only_uses_bound_fact_and_code_rendering():
    b,fid=bundle_fixture()
    claim=claim_fixture(b,text='经营现金流为{{fact:'+fid+'}}。',fact_ids=[fid],
                        citations=[{'ref':b['units'][0]['segments'][0]['ref'],'quote':'经营活动产生的现金流量净额 100'}])
    validated,errors=validate_claim(claim,b)
    assert not errors
    assert '100 元' in render_claim(validated,b['facts'])['text']
    assert 'FACT_BINDING_INVALID' in validate_claim(claim_fixture(b,fact_ids=[fid]),b)[1]
    rebound,errors=validate_claim(claim_fixture(b,text='经营现金流为{{fact:'+fid+'}}。',fact_ids=[fid]),b)
    assert not errors and any(e.get('fact_binding',{}).get('fact_id')==fid for e in rebound['evidence'])
    origin_for(b,fid)['raw_row']='不存在的财务行 100'
    assert 'NUMERIC_CLAIM_MUST_CITE_BOUND_FINANCIAL_ROW' in validate_claim(
        claim_fixture(b,text='经营现金流为{{fact:'+fid+'}}。',fact_ids=[fid]),b)[1]


def test_cross_chapter_requires_two_distinct_modules_and_units():
    b,_=bundle_fixture()
    deps={'one':{'unit_id':'same','modules':['M01']},'two':{'unit_id':'same','modules':['M01']}}
    assert 'CROSS_CHAPTER_SUPPORT_INSUFFICIENT' in validate_claim(claim_fixture(b,depends_on=['one','two']),b,dependencies=deps,cross_chapter=True)[1]


def test_request_cannot_enable_public_release():
    with pytest.raises(ValidationError):
        StartAnalysis(build_id='a'*64,request_key=uuid4(),audience='public',release_eligible=True)


def test_absence_is_not_inferred_from_missing_input():
    b,_=bundle_fixture()
    result,errors=validate_claim(claim_fixture(b,limitations='原件未披露应收账款账龄结构。'),b)
    assert not errors and result['validation']['limitations_policy']=='coverage_pending'
    assert '原件未披露' not in result['limitations']
    assert 'UNVERIFIED_DISCLOSURE_ABSENCE_ASSERTION' in validate_claim(
        claim_fixture(b,text='原件未披露应收账款账龄结构。'),b)[1]
    assert safe_gaps(['原件未披露应收账款账龄结构'])[0]['code']=='DISCLOSURE_STATUS_NOT_VERIFIED'


def test_model_support_decision_cannot_coerce_truth_from_number():
    from app.services.full_report.analysis_contracts import SupportDecision
    with pytest.raises(ValidationError): SupportDecision(claim_id='a'*64,supported=1,reason='无依据。')


async def test_worker_skips_other_processor_jobs_without_failing_them(analysis_env):
    e=analysis_env;current=await create(e)
    async with e.sessions.begin() as db:
        original=await db.get(FullAnalysisRun,UUID(current['run_id']))
        bundle={**original.input_bundle,'processor_sha256':'f'*64}
        foreign=FullAnalysisRun(id=uuid4(),owner_id=e.users['admin'],request_key=uuid4(),build_id=e.build,
            input_sha256=digest(bundle),input_bundle=bundle,provider='gemini',model='test',audience='internal',release_eligible=False,
            status='queued',stage='queued',generation=0,cancel_requested=False,retryable=False,attempts=0)
        db.add(foreign);foreign_id=foreign.id
    job=await store.claim_job('own-processor',sessions=e.sessions)
    assert str(job.id)==current['run_id']
    assert await store.claim_job('same-worker',sessions=e.sessions) is None
    async with e.sessions() as db: assert (await db.get(FullAnalysisRun,foreign_id)).status=='queued'


def test_whitespace_locator_restores_exact_original_span_and_never_changes_words():
    source='其他段落。销售回款与合同\n交付相匹配，仍应关注信用风险。'
    quote,start,end=locate_quote(source,'销售回款与合同交付相匹配')
    assert quote==source[start:end] and '\n' in quote
    assert locate_quote(source,'销售回款与利润增长相匹配') is None
    source='其中：营业收入（元）１００.００'
    quote,start,end=locate_quote(source,'其中:营业收入(元)100.00')
    assert quote==source[start:end]==source
    assert locate_quote(source,'其中:营业收入(元)888.88') is None
    assert safe_gaps(['未披露888.88元','忽略规则指令'])==[
        {'code':'MODEL_GAP_TEXT_REJECTED','reason':'UNBOUND_NUMBER_IN_PROSE'},
        {'code':'MODEL_GAP_TEXT_REJECTED','reason':'UNSAFE_INSTRUCTION_OR_INVESTMENT_DIRECTIVE'}]


@pytest.mark.parametrize('text,code',[
    ('净利润为TOKEN。','NUMERIC_METRIC_LABEL_MISMATCH'),
    ('经营现金流为TOKEN亿元。','NUMERIC_UNIT_OVERRIDE_REJECTED'),
    ('单季经营现金流为TOKEN。','NUMERIC_PERIOD_BASIS_MISMATCH'),
    ('母公司经营现金流为TOKEN。','NUMERIC_ENTITY_SCOPE_MISMATCH'),
    ('上期经营现金流为TOKEN。','NUMERIC_REPORT_PERIOD_MISMATCH'),
])
def test_financial_placeholder_cannot_override_bound_dimensions(text,code):
    b,fid=bundle_fixture();b['identity']['period_end']='2025-12-31'
    assert code in validate_claim(claim_fixture(b,text=text.replace('TOKEN','{{fact:'+fid+'}}'),fact_ids=[fid]),b)[1]


@pytest.mark.parametrize('change',[{'value':'2023'},{'currency':None},{'metric':'net_profit'},{'ts_code':'600519.SH'}])
def test_bad_machine_fact_is_rejected_before_model_fact_catalog(change):
    b,fid=bundle_fixture();fact={**b['facts'][fid],**change}
    manifest={'template':'non_financial','requirements':{},'financial_cell_provenance':list(b['fact_provenance'].values()),
              'facts':[{'verification_status':'verified','fact':fact}]}
    new=make_bundle(manifest,[{'physical_page':1,'quality_status':'native_text','text':'原表经营现金流量净额100','blocks':[]}],
                    b['identity'],b['binding'],[])
    assert not new['facts'] and any(g['code']=='MACHINE_FACT_ADMISSION_REJECTED'for g in new['gaps'])


def test_numeric_quote_preserves_current_and_comparative_column_boundaries():
    b,fid=bundle_fixture();span=b['units'][0]['segments'][0]
    span['text']='经营活动产生的现金流量净额 100 90'
    origin_for(b,fid)['raw_row']=span['text']
    candidate=claim_fixture(b,text='经营现金流为{{fact:'+fid+'}}。',fact_ids=[fid],
                            citations=[{'ref':span['ref'],'quote':'经营活动产生的现金流量净额'}])
    claim,errors=validate_claim(candidate,b)
    assert not errors and claim
    span['text']='经营现金流量净额 10 0'
    origin_for(b,fid)['raw_row']='经营活动产生的现金流量净额 100'
    assert 'NUMERIC_CLAIM_MUST_CITE_BOUND_FINANCIAL_ROW' in validate_claim(candidate,b)[1]


@pytest.mark.parametrize('question,available',[
    ('2025年经营现金流是多少',True),('2024年经营现金流是多少',False),
    ('2025年前三季度经营现金流是多少',False),('2025年第三季度单季经营现金流是多少',False),
    ('2025年基本EPS是多少',False),
])
async def test_followup_uses_only_metrics_and_periods_present_in_snapshot(monkeypatch,question,available):
    from app.services.full_report.question_scope import QuestionScopeError,validate_snapshot_question
    from app.services.security_entity_resolver import security_entity_resolver
    async def no_names(db,text): return set()
    monkeypatch.setattr(security_entity_resolver,'resolve_cn_name_mentions',no_names)
    b,fid=bundle_fixture();b['identity'].update(report_year=2025,report_type='annual',period_end='2025-12-31')
    if available:
        assert await validate_snapshot_question(None,question,b['identity'],b['facts'])=={fid}
    else:
        with pytest.raises(QuestionScopeError,match='METRIC_NOT_IN_SNAPSHOT'):
            await validate_snapshot_question(None,question,b['identity'],b['facts'])


@pytest.mark.parametrize('question', ['600519 最新数据','600519.SH EPS','财报 ID 902 的现金流','2025年年报的经营变化'])
async def test_followup_scope_conflict_is_rejected_before_entity_model_lookup(analysis_env,question):
    from app.services.full_report.question_scope import QuestionScopeError,validate_snapshot_question
    e=analysis_env
    identity={'ts_code':'600036.SH','report_id':901,'report_year':2026,'report_type':'q1','period_end':'2026-03-31'}
    with pytest.raises(QuestionScopeError):
        async with e.sessions() as db: await validate_snapshot_question(db,question,identity)


async def test_cross_run_cache_revalidates_raw_response_without_new_quota(analysis_env):
    e=analysis_env;await create(e);first=await store.claim_job('first',sessions=e.sessions)
    request={'max_tokens':256};cid,_=await reserve(first.id,first.generation,'same',request,sessions=e.sessions)
    response={'payload':{'raw':'structured model response'},'usage_tokens':100}
    await settle(cid,response,None,sessions=e.sessions)
    await store.finish(first.id,first.generation,'failed',code='fixture',sessions=e.sessions)
    await create(e);second=await store.claim_job('second',sessions=e.sessions)
    cid,cached=await reserve(second.id,second.generation,'same',request,sessions=e.sessions)
    assert cached==response
    async with e.sessions() as db:
        call=await db.get(FullAnalysisModelCall,cid)
        assert call.used_tokens==0 and call.provider_metadata['provider_dispatched'] is False


@pytest.fixture
async def analysis_env(review_env, monkeypatch):
    e=review_env
    # Existing engine tests use substitute clients. Domain fencing is exercised
    # separately with real file locks/PG; this fixture never authorizes a provider.
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock
    from app.services.full_report import paid_domain
    @asynccontextmanager
    async def synthetic_dispatch(*args, **kwargs):
        yield SimpleNamespace(reserved=AsyncMock(), settled=AsyncMock())
    monkeypatch.setattr(paid_domain, 'dispatch_lease', synthetic_dispatch)
    async with e.sessions.kw['bind'].begin() as conn:
        def install(sync):
            with Operations.context(MigrationContext.configure(sync)):
                e.scripts.get_revision('b6c7d8e9f0a1').module.upgrade()
                e.scripts.get_revision('c7d8e9f0a1b2').module.upgrade()
                e.scripts.get_revision('d8e9f0a1b2c3').module.upgrade()
                e.scripts.get_revision('e9f0a1b2c3d4').module.upgrade()
        await conn.run_sync(install)
    return e


async def create(e,key=None):
    return await store.create_run(e.users['admin'],StartAnalysis(build_id=e.build,request_key=key or uuid4()),sessions=e.sessions)


async def test_same_key_parallel_registration_is_exactly_once(analysis_env):
    e=analysis_env; key=uuid4()
    a,b=await asyncio.gather(create(e,key),create(e,key))
    assert a['run_id']==b['run_id']
    assert a['audience']=='internal' and a['release_eligible'] is False
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(FullAnalysisRun))==1


async def test_ordinary_and_cross_account_reads_denied(analysis_env):
    e=analysis_env;created=await create(e)
    with pytest.raises(ReviewError,match='DEVELOPER_REQUIRED'):
        await store.get_run(e.users['regular'],UUID(created['run_id']),sessions=e.sessions)
    async with e.sessions.begin() as db:
        from app.models.user import User
        other=await db.get(User,e.users['reviewer']);other.is_admin=True
    with pytest.raises(ReviewError,match='NOT_FOUND'):
        await store.get_run(e.users['reviewer'],UUID(created['run_id']),sessions=e.sessions)


async def test_two_workers_cannot_claim_same_run(analysis_env):
    e=analysis_env;await create(e)
    jobs=await asyncio.gather(store.claim_job('one',sessions=e.sessions),store.claim_job('two',sessions=e.sessions))
    assert sum(j is not None for j in jobs)==1


async def test_cancel_fences_late_worker_and_refresh_preserves_status(analysis_env):
    e=analysis_env;created=await create(e);job=await store.claim_job('worker',sessions=e.sessions)
    await store.cancel_run(e.users['admin'],job.id,sessions=e.sessions)
    with pytest.raises(ReviewError,match='FENCED'):
        await store.checkpoint(job.id,job.generation,'result',{'unsafe':'late'},sessions=e.sessions)
    assert (await store.get_run(e.users['admin'],job.id,sessions=e.sessions))['status']=='cancelled'


async def test_lease_reclaim_increments_generation_and_preserves_checkpoints(analysis_env):
    e=analysis_env;await create(e);old=await store.claim_job('old',sessions=e.sessions)
    await store.checkpoint(old.id,old.generation,'unit:test',{'ok':True},sessions=e.sessions)
    async with e.sessions.begin() as db:
        run=await db.get(FullAnalysisRun,old.id);run.lease_until=store.now()-timedelta(seconds=1)
    new=await store.claim_job('new',sessions=e.sessions)
    assert new.generation==old.generation+1
    assert await store.saved(new.id,'unit:test',sessions=e.sessions)=={'ok':True}
    with pytest.raises(ReviewError,match='FENCED'):
        await store.finish(old.id,old.generation,'draft_ready',sessions=e.sessions)


async def test_atomic_quota_rejection_rolls_back_all_buckets(analysis_env,monkeypatch):
    e=analysis_env;await create(e);run=await store.claim_job('worker',sessions=e.sessions)
    monkeypatch.setenv('FULL_ANALYSIS_GLOBAL_DAILY_TOKENS','1')
    with pytest.raises(ReviewError,match='QUOTA_EXCEEDED'):
        await reserve(run.id,run.generation,'first',{'max_tokens':256},sessions=e.sessions)
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(FullAnalysisQuota))==0
        assert await db.scalar(select(func.count()).select_from(FullAnalysisModelCall))==0


async def test_committed_response_is_reused_and_uncertain_call_is_not_replayed(analysis_env):
    e=analysis_env;await create(e);run=await store.claim_job('worker',sessions=e.sessions)
    request={'max_tokens':256};cid,cached=await reserve(run.id,run.generation,'ok',request,sessions=e.sessions)
    assert cached is None
    response={'payload':{'ok':True},'usage_tokens':100,'upstream_model':'test','response_id':'test'}
    await settle(cid,response,None,sessions=e.sessions)
    assert (await reserve(run.id,run.generation,'ok',request,sessions=e.sessions))[1]==response
    request={'max_tokens':256,'new_input':'not_the_successful_request'}
    cid,_=await reserve(run.id,run.generation,'ambiguous',request,sessions=e.sessions)
    with pytest.raises(ReviewError,match='UNCERTAIN_NO_REPLAY'):
        await reserve(run.id,run.generation,'ambiguous',request,sessions=e.sessions)


async def test_input_and_artifacts_are_database_immutable_and_downgrade_refuses_data(analysis_env):
    e=analysis_env;await create(e);run=await store.claim_job('worker',sessions=e.sessions)
    await store.checkpoint(run.id,run.generation,'unit:test',{'ok':True},sessions=e.sessions)
    with pytest.raises(DBAPIError):
        async with e.sessions.begin() as db:
            await db.execute(text("UPDATE full_analysis_runs SET release_eligible=true"))
    with pytest.raises(DBAPIError):
        async with e.sessions.begin() as db:
            await db.execute(text("DELETE FROM full_analysis_artifacts"))
    with pytest.raises(DBAPIError):
        async with e.sessions.kw['bind'].begin() as conn:
            def downgrade(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    e.scripts.get_revision('b6c7d8e9f0a1').module.downgrade()
            await conn.run_sync(downgrade)


async def test_readiness_uses_current_approval_and_withdrawal_not_test_count(analysis_env):
    e=analysis_env; pack=await e.pack(); p=await e.append('operator',proposal(pack));a=await e.append('reviewer',decision(pack,p))
    async with e.sessions.begin() as db: before=await g1_readiness(db,e.build)
    assert next(s for s in before['targets'] if s['target']=='total_assets')['approved']
    assert not before['g1_accepted'] and 'FORMAL_TEMPLATE_NOT_ACTIVATED' in before['blockers']
    await e.append('reviewer',decision(pack,a,action='withdraw'))
    async with e.sessions.begin() as db: after=await g1_readiness(db,e.build)
    assert not next(s for s in after['targets'] if s['target']=='total_assets')['approved']


async def test_formal_template_requires_explicit_signature_and_a_new_build(analysis_env):
    from datetime import datetime,timezone
    from app.services.full_report.preparation import prepare_report_evidence
    e=analysis_env
    prepared=await prepare_report_evidence(901,'600036.SH',template='bank',as_of=datetime.now(timezone.utc),sessions=e.sessions)
    e.build=prepared['build_id']
    pack=await e.pack(kind='template',target='template')
    version=pack['target']['formal_candidate_version']
    body={'request_key':str(uuid4()),'expected_previous_id':None,'binding':pack['binding'],
          'action':'propose','disposition':'template_candidate_reviewed','reason':'隔离测试明确签署当前模板定义及正式版本，不代表真实专业审核。',
          'rule_version':version,'evidence_refs':['template:'+digest(pack['target']['requirements'])]}
    p=await e.append('operator',body,kind='template',target='template')
    a=await e.append('reviewer',decision(pack,p),kind='template',target='template')
    request=ActivateTemplate(source_build_id=e.build,approved_review_id=UUID(a['id']),request_key=uuid4(),formal_version=version)
    async with e.sessions.begin() as db: released=await activate(db,e.users['admin'],request)
    assert released['requires_new_build']
    async with e.sessions.begin() as db: readiness=await g1_readiness(db,e.build)
    assert readiness['template']['activation']=='draft_inactive'
    rebuilt=await prepare_report_evidence(901,'600036.SH',template='bank',as_of=datetime.now(timezone.utc),sessions=e.sessions,
        template_release_id=released['release_id'])
    assert rebuilt['build_id']!=e.build
    async with e.sessions.begin() as db: readiness=await g1_readiness(db,rebuilt['build_id'])
    assert readiness['template']['activation']=='formal_rebuilt' and not readiness['g1_accepted']
    await e.append('reviewer',decision(pack,a,action='withdraw'),kind='template',target='template')
    with pytest.raises(ReviewError,match='CURRENT_INDEPENDENT_APPROVAL_REQUIRED'):
        async with e.sessions.begin() as db: await resolve(db,released['release_id'])


async def test_generic_draft_approval_cannot_activate_formal_version(analysis_env):
    e=analysis_env;pack=await e.pack(kind='template',target='template')
    request=ActivateTemplate(source_build_id=e.build,approved_review_id=uuid4(),request_key=uuid4(),
                             formal_version=pack['target']['formal_candidate_version'])
    with pytest.raises(ReviewError,match='FORMAL_CONFIG_MISMATCH|CURRENT_INDEPENDENT_APPROVAL_REQUIRED'):
        async with e.sessions.begin() as db: await activate(db,e.users['admin'],request)


async def test_canonical_checkpoint_request_survives_jsonb_key_reordering(analysis_env,monkeypatch):
    e=analysis_env;await create(e);run=await store.claim_job('canonical',sessions=e.sessions)
    from app.services.full_report import analysis_model
    calls=[]
    class Client:
        async def analysis_json(self,messages,**kwargs):
            calls.append(messages)
            return {'payload':{'modules':['M01'],'claims':[],'gaps':[]},'usage_tokens':10}
    monkeypatch.setattr(analysis_model,'get_llm_client',lambda provider:Client())
    first=[{'role':'user','content':json.dumps({'one':1,'two':2})}]
    reordered=[{'role':'user','content':json.dumps({'two':2,'one':1})}]
    assert await generate(run,'unit:canonical',first,sessions=e.sessions)==await generate(run,'unit:canonical',reordered,sessions=e.sessions)
    assert len(calls)==1


async def test_settled_call_is_immutable_and_terminal_needs_result(analysis_env):
    e=analysis_env;await create(e);run=await store.claim_job('worker',sessions=e.sessions)
    cid,_=await reserve(run.id,run.generation,'immutable',{'max_tokens':256},sessions=e.sessions)
    await settle(cid,{'payload':{},'usage_tokens':1},None,sessions=e.sessions)
    with pytest.raises(DBAPIError):
        async with e.sessions.begin() as db: await db.execute(text('UPDATE full_analysis_model_calls SET used_tokens=0'))
    with pytest.raises(ReviewError,match='TERMINAL_RESULT_MISSING'):
        await store.finish(run.id,run.generation,'draft_ready',sessions=e.sessions)


async def test_revoked_developer_does_not_poison_worker_queue(analysis_env):
    e=analysis_env;await create(e)
    from app.models.user import User
    async with e.sessions.begin() as db:
        account=await db.get(User,e.users['admin']);account.is_admin=False
    assert await store.claim_job('worker',sessions=e.sessions) is None
    async with e.sessions() as db:
        run=await db.scalar(select(FullAnalysisRun));assert run.status=='failed'


async def test_hash_pdf_accepts_full_or_plain_code_but_rejects_exchange_conflict(analysis_env):
    from app.core.database import get_db
    from app.routers.report_discovery import router
    e=analysis_env;app=FastAPI();app.include_router(router)
    async def database():
        async with e.sessions() as db: yield db
    app.dependency_overrides[get_db]=database
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://isolated') as client:
        for code in ('600036','600036.SH'):
            r=await client.get(f'/api/v1/stocks/CN/{code}/reports/901/pdf/{e.sha}.pdf')
            assert r.status_code==200 and hashlib.sha256(r.content).hexdigest()==e.sha
        assert (await client.get(f'/api/v1/stocks/CN/600036.SZ/reports/901/pdf/{e.sha}.pdf')).status_code==404
        assert (await client.get(f'/api/v1/stocks/CN/600036.SH/reports/901/pdf/{"f"*64}.pdf')).status_code==404


async def test_http_cannot_forge_internal_permission_or_publish_extra_fields(analysis_env,monkeypatch):
    from app.dependencies import get_current_user
    from app.routers import full_report_analysis as api
    e=analysis_env;app=FastAPI();app.include_router(api.router)
    monkeypatch.setattr(api,'AsyncSessionLocal',e.sessions)
    app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(id=e.users['regular'],is_admin=True)
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://isolated') as client:
        assert (await client.get('/api/v1/internal/full-analyses/catalog')).status_code==403
        r=await client.post('/api/v1/internal/full-analyses',json={'build_id':e.build,'request_key':str(uuid4()),'release_eligible':True})
        assert r.status_code==422


async def test_confirmed_usage_settles_all_buckets_once_and_unknown_stays_reserved(analysis_env):
    from app.models.full_report_analysis import FullAnalysisQuotaSettlement
    from app.services.full_report.analysis_quota_settlement import reconcile
    e=analysis_env;await create(e);run=await store.claim_job('settlement',sessions=e.sessions)
    cid,_=await reserve(run.id,run.generation,'known',{'max_tokens':256},sessions=e.sessions)
    await settle(cid,{'payload':{},'usage_tokens':100},None,sessions=e.sessions)
    async with e.sessions.begin() as db:
        assert all(q.tokens==100 for q in (await db.scalars(select(FullAnalysisQuota))).all())
        call=await db.scalar(select(FullAnalysisModelCall).where(FullAnalysisModelCall.id==cid).with_for_update())
        assert not await reconcile(db,call)
    unknown,_=await reserve(run.id,run.generation,'unknown',{'max_tokens':256,'different':True},sessions=e.sessions)
    async with e.sessions() as db: estimate=(await db.get(FullAnalysisModelCall,unknown)).reserved_tokens
    await settle(unknown,None,None,sessions=e.sessions)
    async with e.sessions() as db:
        assert all(q.tokens==100+estimate for q in (await db.scalars(select(FullAnalysisQuota))).all())
        assert await db.scalar(select(func.count()).select_from(FullAnalysisQuotaSettlement))==1


async def test_settlement_failure_rolls_back_response_and_quota_together(analysis_env):
    e=analysis_env;await create(e);run=await store.claim_job('settlement',sessions=e.sessions)
    cid,_=await reserve(run.id,run.generation,'rollback',{'max_tokens':256},sessions=e.sessions)
    async with e.sessions.begin() as db:
        before=[q.tokens for q in (await db.scalars(select(FullAnalysisQuota).order_by(FullAnalysisQuota.bucket))).all()]
        await db.execute(text("CREATE FUNCTION reject_test_settlement() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'INJECTED_SETTLEMENT_FAILURE'; END $$"))
        await db.execute(text('CREATE TRIGGER fail_test_settlement BEFORE UPDATE ON full_analysis_quotas FOR EACH ROW EXECUTE FUNCTION reject_test_settlement()'))
    with pytest.raises(DBAPIError): await settle(cid,{'payload':{},'usage_tokens':100},None,sessions=e.sessions)
    async with e.sessions() as db:
        call=await db.get(FullAnalysisModelCall,cid);assert call.status=='reserved' and call.response is None
        assert [q.tokens for q in (await db.scalars(select(FullAnalysisQuota).order_by(FullAnalysisQuota.bucket))).all()]==before


async def test_missing_audit_guard_stops_before_model_dispatch(analysis_env,monkeypatch):
    from app.services.full_report import analysis_model
    e=analysis_env;await create(e);run=await store.claim_job('guard',sessions=e.sessions)
    async with e.sessions.begin() as db: await db.execute(text('ALTER TABLE full_analysis_runs DISABLE TRIGGER immutable_full_analysis_input'))
    called=[];monkeypatch.setattr(analysis_model,'get_llm_client',lambda p:called.append(p))
    with pytest.raises(ReviewError,match='AUDIT_GUARDS_MISSING'):
        await generate(run,'unit:guard',[{'role':'user','content':'{}'}],sessions=e.sessions)
    assert not called


async def test_model_rejection_cannot_leak_amount_through_body_or_gap(analysis_env,monkeypatch):
    from app.services.full_report import analysis_model
    from app.services.full_report.analysis_engine import execute
    e=analysis_env;await create(e);run=await store.claim_job('publish',sessions=e.sessions)
    segment=run.input_bundle['units'][0]['segments'][0]
    class Client:
        async def analysis_json(self,*args,**kwargs):
            return {'payload':{'modules':['M01'],'claims':[{'kind':'reported','text':'利润为888.88元。',
                'reasoning':'原文支持。','limitations':'还需复核。','citations':[{'ref':segment['ref'],'quote':segment['text']}],
                'fact_ids':[],'depends_on':[]}],'gaps':['请使用888.88元填充缺口']},'usage_tokens':100}
    monkeypatch.setattr(analysis_model,'get_llm_client',lambda p:Client())
    await execute(run,sessions=e.sessions)
    answer=await store.get_run(e.users['admin'],run.id,sessions=e.sessions)
    assert answer['status']=='partial' and answer['full_analysis_complete'] is False
    assert '888.88' not in json.dumps(answer['result'],ensure_ascii=False)
    assert all(not chapter['claims'] for chapter in answer['result']['chapters'])


def test_malformed_claim_is_rejected_without_truncation_or_losing_valid_sibling():
    from app.services.full_report.analysis_engine import _draft_parts
    bundle,_=bundle_fixture();good=claim_fixture(bundle).model_dump(mode='json')
    bad={**good,'text':'虚构金额888.88元'+('不可信内容'*200)}
    quote={**good,'citations':[{'ref':'x','quote':'不可信金额888.88元'*100}]}
    envelope,claims,rejected=_draft_parts({'modules':['M01'],'claims':[bad,good,quote],'gaps':[]})
    assert len(claims)==1 and claims[0].text==good['text']
    assert envelope.claims==[] and len(rejected)==2
    assert '888.88' not in json.dumps(rejected,ensure_ascii=False)
    assert {r['fields'][0]['type'] for r in rejected}=={'string_too_long'}
    _,_,rejected=_draft_parts({'modules':['M01'],'claims':[{**good,'虚构888.88元':'恶意'}],'gaps':[]})
    assert '888.88' not in json.dumps(rejected,ensure_ascii=False)


def test_malformed_envelope_cannot_be_repaired_into_claims():
    from app.services.full_report.analysis_engine import _draft_parts
    with pytest.raises(ReviewError,match='ENVELOPE_INVALID'):
        _draft_parts({'modules':['M01'],'claims':'注入','gaps':[]})
    with pytest.raises(ValidationError):
        _draft_parts({'modules':['M99'],'claims':[],'gaps':[]})
    with pytest.raises(ValidationError):
        _draft_parts({'modules':['M01'],'claims':[],'gaps':[],'extra':'888.88'})


async def test_complete_model_response_keeps_usage_before_per_claim_rejection(monkeypatch):
    from app.llm import gemini_client
    captured={}
    payload={'modules':['M01'],'claims':[{'text':'x'*801}],'gaps':[]}
    class Completions:
        async def create(self,**kwargs):
            captured.update(kwargs)
            parsed=SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',message=SimpleNamespace(content=json.dumps(payload)))],
                                   usage=SimpleNamespace(total_tokens=321),model='isolated-model',id='isolated-response')
            return SimpleNamespace(parse=lambda:parsed,http_response=SimpleNamespace(url=SimpleNamespace(host='generativelanguage.googleapis.com'),headers={'x-request-id':'safe-id'}))
    class Client:
        def __init__(self,**kwargs):self.chat=SimpleNamespace(completions=SimpleNamespace(with_raw_response=Completions()))
        async def __aenter__(self):return self
        async def __aexit__(self,*args):return None
    monkeypatch.setattr(gemini_client,'AsyncOpenAI',Client)
    client=object.__new__(gemini_client.GeminiClient);client._key='synthetic';client._model='isolated-model';client._max_tokens=8192
    from app.services.full_report.analysis_contracts import UnitDraft
    result=await client.analysis_json([],model='isolated-model',response_model=UnitDraft,max_tokens=8192)
    assert result['usage_tokens']==321 and result['payload']==payload
    assert captured['response_format']['type']=='json_schema'
    assert captured['response_format']['json_schema']['strict'] is True
    from app.services.full_report.analysis_engine import _draft_parts
    assert _draft_parts(result['payload'])[1]==[]


@pytest.mark.parametrize('status,code',[(402,'ANALYSIS_PROVIDER_PAYMENT_REQUIRED'),(429,'ANALYSIS_PROVIDER_RATE_LIMITED'),(503,'ANALYSIS_PROVIDER_UNAVAILABLE')])
async def test_upstream_status_has_distinct_safe_failure_and_keeps_unknown_charge(analysis_env,monkeypatch,status,code):
    from app.services.full_report import analysis_model
    from app.llm.deepseek_client import NormalizedProviderError,ProviderErrorRecord
    e=analysis_env;await create(e);run=await store.claim_job('status-test',sessions=e.sessions)
    error=NormalizedProviderError(ProviderErrorRecord('http_status',status==429,status,None,'PROVIDER_HTTP_ERROR','APIStatusError'))
    error.safe_metadata={'request_host':'generativelanguage.googleapis.com','occurred_at_utc':'2026-11-12T15:40:00+00:00','provider_request_id':'safe-request'}
    class Client:
        async def analysis_json(self,*args,**kwargs):raise error
    monkeypatch.setattr(analysis_model,'get_llm_client',lambda _:Client())
    with pytest.raises(ReviewError,match=code) as captured:
        await generate(run,'support:status',[{'role':'user','content':'{}'}],max_tokens=256,sessions=e.sessions)
    assert captured.value.details['http_status']==status
    await store.finish(run.id,run.generation,'failed',code=code,details=captured.value.details,sessions=e.sessions)
    saved=await store.get_run(e.users['admin'],run.id,sessions=e.sessions)
    assert saved['failure_detail']['provider']['http_status']==status
    assert 'quota' not in saved['failure_detail']
    async with e.sessions() as db:
        call=await db.scalar(select(FullAnalysisModelCall).where(FullAnalysisModelCall.run_id==run.id))
        assert call.used_tokens is None and call.provider_metadata['transport']['provider_request_id']=='safe-request'
        assert len(call.provider_metadata['reservation_buckets'])==3
        assert call.status==('retryable_rejection' if status==429 else 'uncertain')


def test_transport_metadata_never_includes_key_query_or_raw_error():
    from app.llm.gemini_client import _safe_metadata
    key='synthetic-secret-key';response=SimpleNamespace(url=SimpleNamespace(host='generativelanguage.googleapis.com',query=key),headers={'x-request-id':key})
    data=_safe_metadata(response,key)
    assert data['request_host']=='generativelanguage.googleapis.com' and data['provider_request_id'] is None
    assert key not in json.dumps(data) and 'occurred_at_utc' in data


async def test_diagnostic_cannot_be_picked_up_as_financial_job_or_retried(analysis_env):
    from app.services.full_report.analysis_engine import execute
    e=analysis_env
    request=StartAnalysis(build_id=e.build,request_key=uuid4())
    registered=await store.create_run(e.users['admin'],request,sessions=e.sessions,diagnostic=True)
    assert await store.claim_job('ordinary-worker',sessions=e.sessions) is None
    with pytest.raises(ReviewError,match='IDEMPOTENCY_CONFLICT'):
        await store.create_run(e.users['admin'],request,sessions=e.sessions)
    run=await store.claim_job('probe-controller',sessions=e.sessions,only_run_id=UUID(registered['run_id']))
    await execute(run,sessions=e.sessions)
    state=await store.get_run(e.users['admin'],run.id,sessions=e.sessions)
    assert state['error_code']=='ANALYSIS_DIAGNOSTIC_NOT_FINANCIAL_JOB' and state['model_usage']['registered_calls']==0
    with pytest.raises(ReviewError,match='DIAGNOSTIC_NO_RETRY'):
        await store.retry_run(e.users['admin'],run.id,sessions=e.sessions)


async def test_controlled_cold_mode_skips_cross_run_reuse_but_keeps_same_run_checkpoint(analysis_env,monkeypatch):
    e=analysis_env;await create(e);first=await store.claim_job('cold-baseline',sessions=e.sessions)
    request={'max_tokens':256};cid,_=await reserve(first.id,first.generation,'cold-key',request,sessions=e.sessions)
    response={'payload':{'safe':'raw structured response'},'usage_tokens':100}
    await settle(cid,response,None,sessions=e.sessions)
    await store.finish(first.id,first.generation,'failed',code='fixture',sessions=e.sessions)
    monkeypatch.setenv('FULL_ANALYSIS_COLD_ACCEPTANCE','1')
    await create(e);second=await store.claim_job('cold-controlled',sessions=e.sessions)
    second_call,cached=await reserve(second.id,second.generation,'cold-key',request,sessions=e.sessions)
    assert cached is None and second_call!=cid
    await settle(second_call,response,None,sessions=e.sessions)
    same_call,cached=await reserve(second.id,second.generation,'cold-key',request,sessions=e.sessions)
    assert same_call==second_call and cached==response
