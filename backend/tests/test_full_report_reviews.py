"""G1 review acceptance: real PostgreSQL, synthetic targets, one real PDF flow."""
from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from fastapi import FastAPI
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import IntegrityError, DBAPIError

from app.core.database import get_db
from app.core.runtime_reliability import AuthPrincipal
from app.dependencies import get_current_user
from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision
from app.models.full_report_review import EvidenceReviewRecord, EvidenceReviewRoleEvent
from app.models.report_document import ReportDocument
from app.models.stock_master import StockMaster
from app.models.user import User
from app.routers.full_report_reviews import router
from app.services.full_report.contracts import PARSER_VERSION, PIPELINE_VERSION
from app.services.full_report.diagnostics import DIAGNOSTIC_VERSION, KEY_FIELD_REQUIREMENTS
from app.services.full_report.financial_cells import FINANCIAL_CELL_VERSION
from app.services.full_report.layout_cells import LAYOUT_CELL_VERSION
from app.services.full_report.parser import digest
from app.services.full_report.preparation import _store_page, prepare_report_evidence
from app.services.full_report.review_contracts import ReviewRequest, RoleChange
from app.services.full_report import reviews
from app.services.full_report.review_inventory import CURRENCY_REVIEW_VERSION
from app.services.full_report.templates import TEMPLATE_VERSION
from app.services.verified_report_revision import EXTRACTION_VERSION
from app.services.report_pdf_storage import archive_verified_pdf
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


@pytest.fixture
async def review_env(isolated_pg, tmp_path, monkeypatch):
    sessions, states = isolated_pg
    engine = sessions.kw['bind']
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / 'alembic'))

    def install(conn):
        ReportDocument.__table__.create(conn)
        StockMaster.__table__.create(conn)
        with Operations.context(MigrationContext.configure(conn)):
            scripts.get_revision('z4a5b6c7d8e9').module.upgrade()
            scripts.get_revision('a5b6c7d8e9f0').module.upgrade()
            scripts.get_revision('a5b6c7d8e9f0').module.downgrade()
            scripts.get_revision('a5b6c7d8e9f0').module.upgrade()

    async with engine.begin() as conn:
        await conn.run_sync(install)
    monkeypatch.setenv('REPORT_PDF_DIR', str(tmp_path))
    source = Path(__file__).parent / 'fixtures/cmb_2026q1.pdf'
    content = source.read_bytes()
    sha = hashlib.sha256(content).hexdigest()
    original = tmp_path / 'report.pdf'
    original.write_bytes(content)
    archive_verified_pdf(str(original), 901, sha, content)
    users = {name: uuid4() for name in ('admin', 'operator', 'reviewer', 'reviewer2', 'regular', 'dual')}
    snapshot = {'revision_schema_version':'full-report-revision-v2','report_id':901, 'ts_code':'600036.SH', 'sha256':sha, 'report_year':2026,
                'report_type':'q1', 'period_end':'2026-03-31', 'title':'招商银行2026年第一季度报告',
                'disclosure_date':'2026-04-29', 'pdf_url':'https://static.cninfo.com.cn/report.pdf'}
    revision_id, build = digest(snapshot), digest(['synthetic-review-fixture', sha])
    # Security fixtures deliberately use synthetic page/fact targets. The separate
    # real-preparation test below exercises the actual 25-page official original.
    page = {'physical_page':1, 'text':'合成审核目标', 'quality_status':'native_text',
            'table_rows':[{'row_id':'p1-r1','cells':[{'cell_id':'p1-r1-c1','raw_text':'100','bbox':[.1,.1,.2,.2]}]}]}
    key, page_hash = _store_page(build, page)
    fid = digest(['fixture-fact', build])
    facts = [{'verification_status':'verified', 'fact':{'fact_id':fid, 'metric':'total_assets',
              'value':'100', 'scope':'consolidated', 'period_end':'2026-03-31', 'basis':'point_in_time',
              'period_start':None, 'unit':'CNY', 'ts_code':'600036.SH',
              'evidence':[{'page_start':1,'pdf_sha256':sha}]}}]
    items = [{'field':field, 'accepted_metrics':sorted(metrics), 'status':'covered' if field=='total_assets' else 'review_required',
              'fact_ids':[fid] if field=='total_assets' else []} for field,metrics in KEY_FIELD_REQUIREMENTS.items()]
    manifest = {'pipeline_version':PIPELINE_VERSION, 'parser_version':PARSER_VERSION,
                'financial_cell_version':FINANCIAL_CELL_VERSION,'layout_cell_version':LAYOUT_CELL_VERSION,
                'fact_extraction_version':EXTRACTION_VERSION,'field_diagnostic_version':DIAGNOSTIC_VERSION,
                'currency_review_inventory':{'rule_version':CURRENCY_REVIEW_VERSION},'template':'bank',
                'key_field_coverage':{'items':items},'field_diagnostics':[], 'facts':facts,
                'requirements':{'M01':['business_model']},'template_version':TEMPLATE_VERSION,
                'page_inventory':[{'physical_page':1,'classification':'substantive','quality_status':'native_text'}],
                'analysis_quality':'pending'}
    async with sessions.begin() as db:
        for name,user_id in users.items():
            db.add(User(id=user_id,username=name,email=f'{name}@test.invalid',hashed_password='test-hash',
                        is_admin=name=='admin',is_active=True))
        db.add(ReportDocument(id=901,ts_code=snapshot['ts_code'],report_year=2026,report_type='q1',
                              period_end=snapshot['period_end'],title=snapshot['title'],disclosure_date=snapshot['disclosure_date'],
                              pdf_url=snapshot['pdf_url'],local_path=str(original),file_sha256=sha))
        await db.flush()
        db.add(ReportRevision(revision_id=revision_id,report_id=901,ts_code=snapshot['ts_code'],sha256=sha,
                              source_url=snapshot['pdf_url'],stored_object_key=f'.report-evidence/901/{sha}.pdf',metadata_snapshot=snapshot))
        await db.flush()
        db.add(ReportEvidenceBuild(build_id=build,revision_id=revision_id,parser_version=PARSER_VERSION,template='bank',
                                   template_version=TEMPLATE_VERSION,physical_pages=1,manifest=manifest,payload_sha256=digest(manifest)))
        await db.flush()
        db.add(ReportPageArtifact(page_id=digest([build,1]),build_id=build,physical_page=1,section_id='unclassified',
                                  quality_status='native_text',storage_key=key,payload_sha256=page_hash))
    async def grant(name, role, *, granted=True, previous=None):
        async with sessions.begin() as db:
            return await reviews.change_role(db,users['admin'],users[name],role,RoleChange(
                request_key=uuid4(),expected_previous_id=previous,granted=granted,reason='isolated permission test'))
    for name,role in [('operator','operator'),('reviewer','reviewer'),('reviewer2','reviewer'),('dual','operator'),('dual','reviewer')]:
        await grant(name,role)
    env=SimpleNamespace(sessions=sessions,states=states,users=users,build=build,fid=fid,sha=sha,
                        revision=revision_id,root=tmp_path,original=original,grant=grant,scripts=scripts)
    async def pack(actor='operator',kind='field',target='total_assets',pages=None):
        async with sessions.begin() as db:
            return await reviews.review_pack(db,users[actor],env.build,kind,target,pages or [])
    async def append(actor, body, kind='field',target='total_assets'):
        async with sessions.begin() as db:
            return await reviews.append_review(db,users[actor],env.build,kind,target,ReviewRequest.model_validate(body))
    env.pack,env.append=pack,append
    yield env


def proposal(pack, **overrides):
    return {'request_key':str(uuid4()),'expected_previous_id':pack['head_id'], 'binding':pack['binding'],
            'action':'propose','disposition':'verified','reason':'逐项核对原值、单位、期间和合并主体。',
            'evidence_refs':[f"fact:{pack['target']['requirement']['fact_ids'][0]}"],**overrides}


def decision(pack, record, action='approve'):
    return {'request_key':str(uuid4()),'expected_previous_id':record['id'],'binding':pack['binding'],
            'action':action,'reference_id':record['id'],'reason':'独立核对原表及上下文后记录本次复核。'}


@pytest.mark.parametrize('extra',[{'actor_id':str(uuid4())},{'actor_role':'reviewer'},{'approved':True},{'created_at':'2026-01-01'}])
def test_request_cannot_forge_review_identity(extra):
    raw={'request_key':str(uuid4()),'expected_previous_id':None,'binding':dict.fromkeys(
        ['revision_id','pdf_sha256','manifest_sha256','evidence_sha256'],'a'*64),
        'action':'propose','disposition':'needs_review','reason':'足够长度的审核说明用于测试。','evidence_refs':['page:1'],**extra}
    with pytest.raises(ValidationError):ReviewRequest.model_validate(raw)


@pytest.mark.asyncio
async def test_independent_approval_idempotency_withdrawal_and_replay(review_env):
    e=review_env;p=await e.pack();body=proposal(p)
    assert p['report_identity']['ts_code']=='600036.SH' and p['binding']['pdf_sha256'] in p['original_archive_url']
    assert not p['fact_publication_allowed']
    first=await e.append('operator',body)
    assert (await e.append('operator',body))['id']==first['id']
    approved=await e.append('reviewer',decision(p,first))
    assert approved['actor_id']==str(e.users['reviewer']) and approved['actor_role']=='reviewer'
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['operator'],e.build,'field','total_assets')
    assert len(history['records'])==2 and history['input_valid'] and history['effective_review_state']=='approve'
    assert not history['g1_accepted']
    revoked=await e.append('reviewer2',decision(p,approved,'withdraw'))
    assert revoked['sequence']==3
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['operator'],e.build,'field','total_assets')
    assert history['effective_review_state']=='withdraw'
    assert await e.pack() is not None


@pytest.mark.asyncio
@pytest.mark.parametrize('actor',['regular','admin'])
async def test_no_implicit_role_even_for_administrator(review_env,actor):
    with pytest.raises(reviews.ReviewError) as err:await review_env.pack(actor)
    assert err.value.status==403


@pytest.mark.asyncio
async def test_self_review_and_operator_approval_are_denied(review_env):
    e=review_env;p=await e.pack();first=await e.append('dual',proposal(p))
    for actor,code in [('dual','REVIEW_INDEPENDENT_REVIEWER_REQUIRED'),('operator','REVIEW_ROLE_REQUIRED')]:
        with pytest.raises(reviews.ReviewError) as err:await e.append(actor,decision(p,first))
        assert err.value.code==code


@pytest.mark.asyncio
async def test_database_role_revocation_and_account_status_override_cached_principal(review_env):
    e=review_env
    async with e.sessions.begin() as db:
        head=await db.scalar(select(EvidenceReviewRoleEvent).where(EvidenceReviewRoleEvent.subject_id==e.users['operator']))
        event_id=head.id
    await e.grant('operator','operator',granted=False,previous=event_id)
    with pytest.raises(reviews.ReviewError):await e.pack('operator')
    async with e.sessions.begin() as db:
        await db.execute(update(User).where(User.id==e.users['reviewer']).values(is_active=False))
    with pytest.raises(reviews.ReviewError) as err:await e.pack('reviewer')
    assert err.value.code=='REVIEW_ACCOUNT_UNAVAILABLE'
    async with e.sessions.begin() as db:
        await db.execute(update(User).where(User.id==e.users['admin']).values(is_admin=False))
    with pytest.raises(reviews.ReviewError):await e.grant('regular','reviewer')


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['manifest','pdf','revision','evidence','unknown_fact','unknown_cell','input_changed','missing_original','bad_page'])
async def test_input_bindings_and_reference_validation(review_env,damage):
    e=review_env;p=await e.pack();body=proposal(p)
    if damage in {'manifest','pdf','revision','evidence'}:
        key={'manifest':'manifest_sha256','pdf':'pdf_sha256','revision':'revision_id','evidence':'evidence_sha256'}[damage]
        body['binding']={**body['binding'],key:'b'*64}
    elif damage=='unknown_fact':body['evidence_refs']=['fact:'+'b'*64]
    elif damage=='unknown_cell':body.update(disposition='needs_review',evidence_refs=['cell:1:p1-r999-c1'])
    elif damage=='input_changed':
        async with e.sessions.begin() as db:await db.execute(update(ReportDocument).values(file_sha256='b'*64))
    elif damage=='missing_original':(e.root/'.report-evidence'/'901'/f'{e.sha}.pdf').unlink()
    else:
        async with e.sessions() as db:
            page=await db.scalar(select(ReportPageArtifact))
            (e.root/'.full-report'/page.storage_key).write_text('broken')
    with pytest.raises(reviews.ReviewError):await e.append('operator',body)
    async with e.sessions() as db:assert await db.scalar(select(func.count()).select_from(EvidenceReviewRecord))==0


@pytest.mark.asyncio
async def test_duplicate_key_different_payload_and_decision_content_replacement_rejected(review_env):
    e=review_env;p=await e.pack();body=proposal(p);first=await e.append('operator',body)
    with pytest.raises(reviews.ReviewError) as err:await e.append('operator',{**body,'reason':'不同的说明不得复用同一请求键。'})
    assert err.value.code=='REVIEW_IDEMPOTENCY_CONFLICT'
    with pytest.raises(ValidationError):ReviewRequest.model_validate({**decision(p,first),'disposition':'verified'})


@pytest.mark.asyncio
async def test_two_workers_same_key_execute_one_append(review_env):
    e=review_env;body=proposal(await e.pack())
    left,right=await asyncio.gather(e.append('operator',body),e.append('operator',body))
    assert left['id']==right['id']
    assert '40P01' not in e.states


@pytest.mark.asyncio
async def test_competing_independent_reviews_yield_one_commit_one_conflict(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p))
    results=await asyncio.gather(e.append('reviewer',decision(p,first)),e.append('reviewer2',decision(p,first)),return_exceptions=True)
    assert sum(isinstance(r,dict) for r in results)==1
    assert any(isinstance(r,reviews.ReviewError) and r.code=='REVIEW_VERSION_CONFLICT' for r in results)
    assert '40P01' not in e.states


@pytest.mark.asyncio
async def test_input_change_before_confirmation_rejects_and_history_remains_stale(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p))
    async with e.sessions.begin() as db:await db.execute(update(ReportDocument).values(disclosure_date='2026-04-30'))
    with pytest.raises(reviews.ReviewError) as err:await e.append('reviewer',decision(p,first))
    assert err.value.code=='REVIEW_INPUT_CHANGED'
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['reviewer'],e.build,'field','total_assets')
    assert len(history['records'])==1 and not history['input_valid'] and not history['g1_accepted']


@pytest.mark.asyncio
async def test_mapping_page_and_template_approval_never_upgrades_build_or_g1(review_env):
    e=review_env
    for kind,target,disposition in [('field','net_profit','mapping_candidate'),('page','1','manual_page_reviewed'),('template','template','template_candidate_reviewed')]:
        p=await e.pack(kind=kind,target=target)
        refs=['page:1'] if kind!='template' else [p['template_ref']]
        raw={'request_key':str(uuid4()),'expected_previous_id':p['head_id'],'binding':p['binding'],
             'action':'propose','disposition':disposition,'reason':'仅为待复核的规则或原页标注，不发布新数值。','evidence_refs':refs,
             'annotation':'明确标注主体、期间及原件定位，等待新 build 核验。','rule_version':'candidate-v1'}
        first=await e.append('operator',raw,kind,target)
        await e.append('reviewer',decision(p,first),kind,target)
        assert not (await e.pack(kind=kind,target=target))['g1_accepted']
    async with e.sessions() as db:
        build=await db.get(ReportEvidenceBuild,e.build)
        assert build.manifest['analysis_quality']=='pending' and build.template_version==TEMPLATE_VERSION
        assert next(i for i in build.manifest['key_field_coverage']['items'] if i['field']=='net_profit')['status']=='review_required'


@pytest.mark.asyncio
async def test_no_verified_missing_field_or_unchecked_non_disclosure(review_env):
    e=review_env;p=await e.pack(target='net_profit')
    raw={'request_key':str(uuid4()),'expected_previous_id':None,'binding':p['binding'],'action':'propose',
         'disposition':'verified','reason':'缺少机器事实不得标记为已核验。','evidence_refs':['page:1']}
    with pytest.raises(reviews.ReviewError):await e.append('operator',raw,target='net_profit')
    with pytest.raises(reviews.ReviewError):await e.append('operator',{**raw,'disposition':'source_not_disclosed'},target='net_profit')


@pytest.mark.asyncio
async def test_rollback_and_database_immutability(review_env):
    e=review_env;p=await e.pack();body=ReviewRequest.model_validate(proposal(p))
    with pytest.raises(RuntimeError):
        async with e.sessions.begin() as db:
            await reviews.append_review(db,e.users['operator'],e.build,'field','total_assets',body)
            raise RuntimeError('injected commit boundary failure')
    async with e.sessions() as db:assert await db.scalar(select(func.count()).select_from(EvidenceReviewRecord))==0
    await e.append('operator',body.model_dump(mode='json'))
    for model in (EvidenceReviewRecord,EvidenceReviewRoleEvent):
        for mutation in (delete(model),update(model).values(sequence=999)):
            async with e.sessions() as db:
                with pytest.raises(IntegrityError,match='EVIDENCE_REVIEW_APPEND_ONLY'):await db.execute(mutation)
                await db.rollback()
    with pytest.raises(DBAPIError,match='REVIEW_AUDIT_DATA_PRESENT'):
        async with e.sessions.begin() as db:
            def reverse(conn):
                with Operations.context(MigrationContext.configure(conn)):
                    e.scripts.get_revision('a5b6c7d8e9f0').module.downgrade()
            conn=await db.connection()
            await conn.run_sync(reverse)



@pytest.mark.asyncio
async def test_http_permissions_and_identity_validation(review_env):
    e=review_env;app=FastAPI();app.include_router(router);actor={'name':'regular'}
    async def identity():
        name=actor['name'];return AuthPrincipal(id=e.users[name],username=name,email='test@test.invalid',is_active=True,is_admin=True,role='reviewer')
    async def database():
        async with e.sessions() as db:yield db
    app.dependency_overrides[get_current_user]=identity;app.dependency_overrides[get_db]=database
    prefix='/api/v1/internal/full-report-reviews'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://review.test') as client:
        endpoint=f'{prefix}/builds/{e.build}/targets/field/total_assets'
        assert (await client.get(endpoint)).status_code==403
        grant={'request_key':str(uuid4()),'expected_previous_id':None,'granted':True,'reason':'普通账号伪造管理员声明仍不能授予权限。'}
        assert (await client.post(f"{prefix}/users/{e.users['regular']}/roles/reviewer",json=grant)).status_code==403
        actor['name']='operator';p=(await client.get(endpoint)).json()
        raw=proposal(p)
        assert (await client.post(endpoint+'/records',json={**raw,'actor_role':'reviewer'})).status_code==422
        first=await client.post(endpoint+'/records',json=raw)
        assert first.status_code==200
        actor['name']='reviewer'
        approved=await client.post(endpoint+'/records',json=decision(p,first.json()))
        assert approved.status_code==200
        assert not (await client.get(endpoint+'/records')).json()['g1_accepted']


@pytest.mark.asyncio
async def test_real_pdf_preparation_review_and_independent_replay(review_env):
    e=review_env
    catalog=json.loads((Path(__file__).parent/'fixtures/full_report_sample_plan.json').read_text())
    source=next(r for r in catalog['samples'] if r['sample_id']=='600036.SH-2026-q1')
    assert hashlib.sha256(e.original.read_bytes()).hexdigest()==source['sha256']
    async with e.sessions.begin() as db:
        db.add(ReportDocument(id=902,ts_code=source['ts_code'],report_year=2026,report_type='q1',period_end='2026-03-31',
                              title=source['title'],disclosure_date=source['disclosure_date'],pdf_url=source['source_url'],
                              local_path=str(e.original),file_sha256=source['sha256']))
    result=await prepare_report_evidence(902,source['ts_code'],as_of=datetime.now(timezone.utc),template='bank',sessions=e.sessions)
    e.build=result['build_id']
    p=await e.pack(target='revenue',pages=[17])
    assert p['pages'][0]['physical_page']==17 and p['target']['requirement']['status']=='covered'
    first=await e.append('operator',proposal(p),target='revenue')
    await e.append('reviewer',decision(p,first),target='revenue')
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['operator'],e.build,'field','revenue')
        build=await db.get(ReportEvidenceBuild,e.build)
    assert history['input_valid'] and len(history['records'])==2 and not history['g1_accepted']
    assert build.physical_pages==25 and build.manifest['analysis_quality']=='pending'


@pytest.mark.asyncio
async def test_corrupt_page_after_approval_invalidates_replay_and_pack(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p))
    await e.append('reviewer',decision(p,first))
    async with e.sessions() as db:page=await db.scalar(select(ReportPageArtifact))
    (e.root/'.full-report'/page.storage_key).write_text('corrupted after signing')
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['reviewer'],e.build,'field','total_assets')
    assert not history['input_valid'] and history['effective_review_state']=='pending'
    assert not history['fact_publication_allowed']
    with pytest.raises(reviews.ReviewError):await e.pack()


@pytest.mark.asyncio
async def test_history_pagination_keeps_approval_scope_and_chain(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p));await e.append('reviewer',decision(p,first))
    async with e.sessions.begin() as db:
        a=await reviews.review_history(db,e.users['operator'],e.build,'field','total_assets',limit=1)
        b=await reviews.review_history(db,e.users['operator'],e.build,'field','total_assets',after=a['next_after'],limit=1)
    assert a['next_after']==1 and b['next_after'] is None
    assert a['records'][0]['sequence']==1 and b['records'][0]['sequence']==2
    assert b['effective_disposition']=='verified' and not b['g1_accepted']


@pytest.mark.asyncio
async def test_real_commit_time_failure_never_returns_uncommitted_signature(review_env):
    from app.routers.full_report_reviews import _transaction
    e=review_env;p=await e.pack();body=ReviewRequest.model_validate(proposal(p))
    async with e.sessions.begin() as db:
        await db.execute(text("""CREATE FUNCTION fail_g1_test_commit() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'INJECTED_REVIEW_COMMIT_FAILURE'; END $$"""))
        await db.execute(text("""CREATE CONSTRAINT TRIGGER fail_g1_test_commit AFTER INSERT ON evidence_review_records
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fail_g1_test_commit()"""))
    async with e.sessions() as db:
        response=await _transaction(db,lambda:reviews.append_review(db,e.users['operator'],e.build,'field','total_assets',body))
    assert response.status_code==503 and b'REVIEW_DATABASE_UNAVAILABLE' in response.body
    async with e.sessions() as db:
        assert await db.scalar(select(func.count()).select_from(EvidenceReviewRecord))==0


@pytest.mark.asyncio
async def test_role_revocation_race_and_no_replay_after_revocation(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p));body=decision(p,first)
    async with e.sessions() as db:
        event=await db.scalar(select(EvidenceReviewRoleEvent).where(EvidenceReviewRoleEvent.subject_id==e.users['reviewer']))
    outcomes=await asyncio.gather(e.append('reviewer',body),e.grant('reviewer','reviewer',granted=False,previous=event.id),return_exceptions=True)
    assert isinstance(outcomes[1],dict)
    assert isinstance(outcomes[0],dict) or isinstance(outcomes[0],reviews.ReviewError)
    with pytest.raises(reviews.ReviewError) as err:await e.append('reviewer',body)
    assert err.value.code=='REVIEW_ROLE_REQUIRED' and '40P01' not in e.states


@pytest.mark.asyncio
async def test_approval_cannot_reference_another_target(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p))
    other=await e.pack(target='net_profit')
    raw={'request_key':str(uuid4()),'expected_previous_id':None,'binding':other['binding'],'action':'propose',
         'disposition':'needs_review','reason':'本指标缺项需单独审核，不能借用其他指标签核。','evidence_refs':['page:1']}
    second=await e.append('operator',raw,target='net_profit')
    with pytest.raises(reviews.ReviewError) as err:
        await e.append('reviewer',{**decision(p,first),'reference_id':second['id']})
    assert err.value.code=='REVIEW_REFERENCE_CONFLICT'


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['parser','template','archive_path','revision_schema'])
async def test_stale_rules_and_bad_revision_metadata_cannot_be_signed(review_env,damage):
    e=review_env
    async with e.sessions.begin() as db:
        old=await db.get(ReportEvidenceBuild,e.build);revision=await db.get(ReportRevision,e.revision)
        manifest=json.loads(json.dumps(old.manifest));revision_id=e.revision
        if damage in {'archive_path','revision_schema'}:
            snapshot={**revision.metadata_snapshot}
            if damage=='revision_schema':snapshot['revision_schema_version']='old-v1'
            revision_id=digest([damage,snapshot])
            db.add(ReportRevision(revision_id=revision_id,report_id=901,ts_code=revision.ts_code,sha256=revision.sha256,
                                  source_url=revision.source_url,stored_object_key='wrong.pdf' if damage=='archive_path' else revision.stored_object_key,
                                  metadata_snapshot=snapshot))
            await db.flush()
        else:manifest['parser_version' if damage=='parser' else 'template_version']='stale-rule'
        new_id=digest([damage,e.build]);e.build=new_id
        db.add(ReportEvidenceBuild(build_id=new_id,revision_id=revision_id,parser_version=PARSER_VERSION,template='bank',
                                   template_version=TEMPLATE_VERSION,physical_pages=1,manifest=manifest,payload_sha256=digest(manifest)))
    with pytest.raises(reviews.ReviewError) as err:await e.pack()
    assert err.value.code in {'REVIEW_RULE_VERSION_CHANGED','REVIEW_EVIDENCE_INTEGRITY_FAILURE'}


@pytest.mark.asyncio
async def test_existing_verified_fact_cannot_be_marked_undisclosed(review_env):
    e=review_env;p=await e.pack();body=proposal(p,disposition='source_not_disclosed',evidence_refs=['page:1'],checked_pages=[1])
    with pytest.raises(reviews.ReviewError) as err:await e.append('operator',body)
    assert err.value.code=='REVIEW_DISCLOSURE_CONTRADICTS_VERIFIED_FACT'


@pytest.mark.asyncio
@pytest.mark.parametrize('table',['evidence_review_records','evidence_review_role_events'])
async def test_truncate_is_blocked_by_database_guard(review_env,table):
    e=review_env
    async with e.sessions() as db:
        with pytest.raises(IntegrityError,match='EVIDENCE_REVIEW_APPEND_ONLY'):
            await db.execute(text(f'TRUNCATE {table}'))
        await db.rollback()


@pytest.mark.asyncio
async def test_missing_guard_fails_closed_even_for_privileged_account(review_env):
    e=review_env
    async with e.sessions.begin() as db:
        await db.execute(text('ALTER TABLE evidence_review_records DISABLE TRIGGER immutable_review'))
    with pytest.raises(reviews.ReviewError) as err:await e.pack()
    assert err.value.code=='REVIEW_AUDIT_GUARDS_MISSING' and err.value.status==503
    with pytest.raises(reviews.ReviewError):await e.grant('regular','reviewer')


@pytest.mark.asyncio
async def test_database_error_does_not_log_annotation_contents(caplog):
    from contextlib import asynccontextmanager
    from sqlalchemy.exc import SQLAlchemyError
    from app.routers.full_report_reviews import _transaction
    @asynccontextmanager
    async def transaction():yield
    async def operation():raise SQLAlchemyError('synthetic-private-annotation')
    response=await _transaction(SimpleNamespace(begin=transaction),operation)
    assert response.status_code==503 and 'synthetic-private-annotation' not in caplog.text


@pytest.mark.asyncio
async def test_old_approval_retry_reports_current_withdrawn_state(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p));body=decision(p,first)
    signed=await e.append('reviewer',body);withdrawn=await e.append('reviewer2',decision(p,signed,'withdraw'))
    replay=await e.append('reviewer',body)
    assert replay['id']==signed['id'] and not replay['record_is_current']
    assert replay['current_review_state']=='withdraw' and replay['current_head_id']==withdrawn['id']


@pytest.mark.asyncio
async def test_idempotent_approval_cannot_bypass_damaged_evidence(review_env):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p));body=decision(p,first)
    await e.append('reviewer',body)
    async with e.sessions() as db:page=await db.scalar(select(ReportPageArtifact))
    (e.root/'.full-report'/page.storage_key).write_text('broken after approval')
    with pytest.raises(reviews.ReviewError):await e.append('reviewer',body)


@pytest.mark.asyncio
@pytest.mark.parametrize('damage',['changed_input','lost_original'])
async def test_withdrawal_remains_possible_when_signing_input_is_no_longer_valid(review_env,damage):
    e=review_env;p=await e.pack();first=await e.append('operator',proposal(p));signed=await e.append('reviewer',decision(p,first))
    if damage=='changed_input':
        async with e.sessions.begin() as db:await db.execute(update(ReportDocument).values(file_sha256='d'*64))
    else:(e.root/'.report-evidence'/'901'/f'{e.sha}.pdf').unlink()
    body=decision(p,signed,'withdraw');withdrawn=await e.append('reviewer2',body)
    assert not withdrawn['signing_input_checked'] and withdrawn['current_review_state']=='withdraw'
    assert (await e.append('reviewer2',body))['id']==withdrawn['id']
    async with e.sessions.begin() as db:
        history=await reviews.review_history(db,e.users['operator'],e.build,'field','total_assets')
    assert not history['input_valid'] and history['effective_review_state']=='withdraw'
    assert len(history['records'])==3


@pytest.mark.asyncio
async def test_old_role_grant_retry_does_not_masquerade_as_active_permission(review_env):
    e=review_env;request=RoleChange(request_key=uuid4(),expected_previous_id=None,granted=True,reason='explicit temporary reviewer assignment')
    async with e.sessions.begin() as db:first=await reviews.change_role(db,e.users['admin'],e.users['regular'],'reviewer',request)
    await e.grant('regular','reviewer',granted=False,previous=UUID(first['id']))
    async with e.sessions.begin() as db:replay=await reviews.change_role(db,e.users['admin'],e.users['regular'],'reviewer',request)
    assert replay['id']==first['id'] and not replay['event_is_current'] and not replay['current_granted']
