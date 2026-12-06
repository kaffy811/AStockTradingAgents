"""Synthetic professional review streams on real PostgreSQL, never actual signoff."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision, ReportSection
from app.services.full_report import reviews
from app.services.full_report.adjudication import ADJUDICATION_VERSION, assessment_pack, validate_assessment
from app.services.full_report.parser import digest
from app.services.full_report.preparation import _store_page, key_field_coverage
from app.services.full_report.readiness import g1_readiness
from app.services.full_report.review_contracts import ReviewRequest
from app.services.full_report.templates import module_requirements
from tests.test_full_report_reviews import review_env, decision  # noqa: F401
from tests.test_chat_review_r7 import isolated_pg  # noqa: F401


@pytest.fixture
async def adjudication_env(review_env):
    e=review_env
    e.engine=e.sessions.kw['bind']
    async with e.engine.begin() as conn:
        def install(sync):
            with Operations.context(MigrationContext.configure(sync)):
                e.scripts.get_revision('f0a1b2c3d4e5').module.upgrade()
                e.scripts.get_revision('f0a1b2c3d4e5').module.downgrade()
                e.scripts.get_revision('f0a1b2c3d4e5').module.upgrade()
        await conn.run_sync(install)
    async with e.sessions.begin() as db:
        old=await db.get(ReportEvidenceBuild,e.build);rev=await db.get(ReportRevision,old.revision_id)
        snapshot={**rev.metadata_snapshot,'available_at':'2026-04-29T23:59:59+00:00'};rid=digest(snapshot)
        manifest=deepcopy(old.manifest);facts=[]
        for metric in ('revenue','net_profit','parent_net_profit','operating_cashflow','total_assets','parent_equity'):
            fact=deepcopy(manifest['facts'][0]);f=fact['fact'];f['metric']=metric;f['fact_id']=digest(metric)
            f['basis']='point_in_time' if metric in {'total_assets','parent_equity'} else 'cumulative'
            f['period_start']=None if f['basis']=='point_in_time' else '2026-01-01';facts.append(fact)
        manifest.update(facts=facts,key_field_coverage=key_field_coverage(snapshot,facts),requirements=module_requirements('bank'))
        manifest['page_inventory'][0]['section_id']='synthetic-section'
        build=digest([manifest,'adjudication-fixture']);e.build=build
        db.add(ReportRevision(revision_id=rid,report_id=rev.report_id,ts_code=rev.ts_code,sha256=rev.sha256,
            source_url=rev.source_url,stored_object_key=rev.stored_object_key,metadata_snapshot=snapshot));await db.flush()
        db.add(ReportEvidenceBuild(build_id=build,revision_id=rid,parser_version=old.parser_version,template=old.template,
            template_version=old.template_version,physical_pages=1,manifest=manifest,payload_sha256=digest(manifest)));await db.flush()
        page={'physical_page':1,'text':'仅用于权限测试的合成页面','quality_status':'native_text','table_rows':[]}
        key,sha=_store_page(build,page);sid=digest([build,'section'])
        db.add(ReportSection(section_id=sid,build_id=build,title='合成章节',page_start=1,page_end=1,classification_status='candidate'))
        db.add(ReportPageArtifact(page_id=digest([build,1]),build_id=build,physical_page=1,section_id=sid,quality_status='native_text',storage_key=key,payload_sha256=sha))
    return e


def body(pack,**changes):
    target=pack['target'];data={'request_key':str(uuid4()),'expected_previous_id':pack['head_id'],'binding':pack['binding'],
        'action':'propose','disposition':target['required_disposition'],'reason':'合成权限测试，逐项对照不可变原件和当前审核范围。',
        'checked_pages':target['required_checked_pages'],'evidence_refs':['page:1'],
        'annotation':'合成的人工核对说明，逐页核对章节、对齐及披露版本；不作为真实专业签核。',
        'rule_version':ADJUDICATION_VERSION,'assessment_sha256':target['assessment_sha256']}
    if target['assessment']['kind']=='publication':
        data['publication_attestation']={'original_url':target['assessment']['original_url'],'official_disclosure_id':'report',
            'confirmed_available_at':'2026-04-29T23:59:59+00:00','version_class':'original_as_disclosed'}
    return {**data,**changes}


async def test_new_streams_close_their_own_gates_only_after_independent_signature(adjudication_env):
    e=adjudication_env;approved={}
    for kind in ('section','alignment','publication'):
        p=await e.pack(kind=kind,target='all');proposed=await e.append('dual',body(p),kind=kind,target='all')
        with pytest.raises(reviews.ReviewError,match='INDEPENDENT_REVIEWER_REQUIRED'):
            await e.append('dual',decision(p,proposed),kind=kind,target='all')
        approved[kind]=await e.append('reviewer',decision(p,proposed),kind=kind,target='all')
    async with e.sessions() as db:state=await g1_readiness(db,e.build)
    assert {s['kind'] for s in state['targets'] if s['approved']} >= {'section','alignment','publication'}
    assert 'SECTION_AND_ALIGNMENT_REVIEW_PENDING' not in state['blockers']
    assert 'HISTORICAL_DISCLOSURE_VERSION_REVIEW_PENDING' not in state['blockers']
    assert not state['g1_accepted'] and not state['release_eligible']  # Fields/template still unsigned.
    p=await e.pack(kind='publication',target='all')
    await e.append('reviewer2',decision(p,approved['publication'],'withdraw'),kind='publication',target='all')
    async with e.sessions() as db:state=await g1_readiness(db,e.build)
    assert 'HISTORICAL_DISCLOSURE_VERSION_REVIEW_PENDING' in state['blockers']


@pytest.mark.parametrize('change',[
    {'assessment_sha256':'f'*64},{'checked_pages':[]},{'annotation':'短注'},
    {'rule_version':'old-rule'},{'evidence_refs':['template:bad']},
])
async def test_incomplete_or_stale_assessment_cannot_be_signed(adjudication_env,change):
    e=adjudication_env;p=await e.pack(kind='section',target='all')
    with pytest.raises(reviews.ReviewError):await e.append('operator',body(p,**change),kind='section',target='all')


async def test_wrong_publication_time_or_record_is_rejected(adjudication_env):
    e=adjudication_env;p=await e.pack(kind='publication',target='all');raw=body(p)
    for change in ({'confirmed_available_at':'2026-04-28T23:59:59Z'},{'official_disclosure_id':'wrong'},
                   {'original_url':'https://evil.invalid/report.pdf'},{'confirmed_available_at':'2026-04-29T23:59:59'}):
        with pytest.raises(reviews.ReviewError,match='ATTESTATION_REQUIRED'):
            await e.append('operator',{**raw,'publication_attestation':{**raw['publication_attestation'],**change}},kind='publication',target='all')


async def test_adjudication_audit_prevents_update_and_destructive_downgrade(adjudication_env):
    e=adjudication_env;p=await e.pack(kind='section',target='all');await e.append('operator',body(p),kind='section',target='all')
    with pytest.raises(DBAPIError):
        async with e.sessions.begin() as db:await db.execute(text("UPDATE evidence_review_records SET target_kind='field'"))
    with pytest.raises(DBAPIError,match='AUDIT_DATA_PRESENT'):
        async with e.engine.begin() as conn:
            def down(sync):
                with Operations.context(MigrationContext.configure(sync)):e.scripts.get_revision('f0a1b2c3d4e5').module.downgrade()
            await conn.run_sync(down)
    assert (await e.pack(kind='section',target='all'))['head_id']


async def test_unknown_mapping_and_missing_financial_fields_need_rebuild(adjudication_env):
    e=adjudication_env
    async with e.sessions() as db:context=await reviews._context(db,e.build,lock=False)
    for kind in ('section','alignment'):
        altered=deepcopy(context);altered.build.manifest=deepcopy(context.build.manifest)
        if kind=='section':altered.build.manifest['page_inventory'][0]['section_id']='unclassified'
        else:altered.build.manifest['key_field_coverage']['items'][0]['status']='review_required'
        p=assessment_pack(altered,kind);pack={'target':p,'head_id':None,'binding':context.binding.model_dump(mode='json')}
        with pytest.raises(reviews.ReviewError,match='REBUILD_REQUIRED'):
            validate_assessment(altered,kind,ReviewRequest.model_validate(body(pack)))


def test_new_optional_fields_do_not_change_legacy_idempotency_payload():
    legacy={'request_key':str(uuid4()),'expected_previous_id':None,'binding':dict.fromkeys(
        ['revision_id','pdf_sha256','manifest_sha256','evidence_sha256'],'a'*64),'action':'propose',
        'disposition':'needs_review','reason':'旧请求键序列化必须保持既有哈希内容。','evidence_refs':['page:1']}
    parsed=ReviewRequest.model_validate(legacy);payload=parsed.review_payload()
    assert 'assessment_sha256' not in payload and 'publication_attestation' not in payload
