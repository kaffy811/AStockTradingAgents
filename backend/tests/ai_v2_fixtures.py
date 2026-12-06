"""Explicit time metadata for local fixtures, never inferred in runtime code."""
import copy


def enrich_context(context):
    context=copy.deepcopy(context)
    # The original reference package omitted lineage timing. New application
    # admission requires it; only this explicit test catalog supplies the data.
    context['input_snapshots']=[{'snapshot_id':'fixture_raw_snapshot','available_at':'2026-11-24T08:00:00Z'}]
    for fact in context['evidence']:
        if fact['metric_id']=='return_20d':
            fact['methodology']['window_start']='2026-10-27'
    return context


def quote_master():
    from datetime import datetime,timezone
    from app.ai_engine_v2.router import MasterIndex,MasterEntity
    return MasterIndex((MasterEntity('CN/SZSE/300166','东方国信','instrument',('300166',),
        datetime(2025,1,1,tzinfo=timezone.utc),datetime(2030,1,1,tzinfo=timezone.utc)),),version='isolated-synthetic-v1')


def quote_packet(snapshot_id):
    from pathlib import Path
    import json
    from app.ai_engine_v2.contracts import StandardDataPacket
    from app.ai_engine_v2.claims import EvidenceContext
    from app.ai_engine_v2.claim_guard import TEMPLATES
    root=Path(__file__).resolve().parents[2]
    c=enrich_context(json.loads((root/'docs/ai-engine-v2/examples/stock_conflict.context.json').read_text()))
    c['fixture_only']=True
    c['evidence']=c['evidence'][:1];c['claim_contracts']=c['claim_contracts'][:1]
    c.update(conflict_flag=False,counter_evidence=[],enabled_capabilities=['quotes'],missing_reason_codes=[],counter_search_status='not_applicable')
    task=c['plan']['tasks'][0];task.update(subtype='quote',required_capabilities=['quotes'])
    task['horizon']={'basis':'latest_published_close','count':None,'start':None,'end':None}
    c['coverage'].update(eligible=1,valid=1,industry_target=0,industry_valid=0)
    c=EvidenceContext.model_validate(c).model_dump(mode='json')
    packet={'schema_version':'standard_data_packet.v2','snapshot_id':str(snapshot_id),'entity_id':'CN/SZSE/300166',
       'trade_date':'2026-11-24','source_time':'2026-11-24T08:00:00Z','fetch_time':'2026-11-24T08:01:00Z',
       'available_time':'2026-11-24T08:00:00Z','as_of':'2026-11-24T08:10:00Z',
       'coverage_ratio':{'valid':1,'eligible':1,'scope_label':'合成报价'},'source_revision':'fixture-v1',
       'trading_status':'closed','freshness':'eod_current','completeness':'complete','execution_status':'succeeded',
       'answer_completeness':'answered','model_status':'disabled','degrade_reason':[],'evidence_refs':['close'],
       'data':{'context':c,'templates':{'quote':TEMPLATES['quote']}}}
    return StandardDataPacket[dict].model_validate_json(json.dumps(packet)).model_dump(mode='json')


async def insert_quote_packet(sessions,snapshot_id):
    from sqlalchemy import text
    from app.ai_engine_v2.postgres_runtime import canonical,digest
    packet=quote_packet(snapshot_id)
    async with sessions.begin() as db:
        await db.execute(text('''INSERT INTO ai_v2.data_snapshots(snapshot_id,entity_id,revision,trade_date,
          source_time,fetch_time,available_time,as_of,source_digest,admission_ref,trading_status,freshness,
          completeness,execution_status,answer_completeness,model_status,coverage_valid,coverage_eligible,
          degrade_reason,evidence_refs,packet,packet_sha256)
          VALUES(:id,'CN/SZSE/300166',1,'2026-11-24','2026-11-24T08:00:00Z','2026-11-24T08:01:00Z',
          '2026-11-24T08:00:00Z','2026-11-24T08:10:00Z',:source,'fixture:quote-v1','closed','eod_current',
          'complete','succeeded','answered','disabled',1,1,'[]','["close"]',CAST(:packet AS jsonb),:digest)'''),
          {'id':snapshot_id,'source':'a'*64,'packet':canonical(packet),'digest':digest(packet)})
    return packet


def quote_envelope(run,answer):
    from uuid import uuid4
    from app.ai_engine_v2.claims import AnswerEnvelope,TaskOutcome,EvidenceContext
    from app.ai_engine_v2.renderer import TrustedFacts,pure_template_fallback
    from app.ai_engine_v2.postgres_runtime import digest
    packet=quote_packet(uuid4());context=EvidenceContext.model_validate(packet['data']['context'])
    rendered=pure_template_fallback(TrustedFacts(context,packet['data']['templates'],allow_fixture_data=True),reason='MODEL_DISABLED')
    return AnswerEnvelope(schema_version='assistant_delivery.v2',answer_id=str(answer),turn_request_id=str(run),
       context_id=context.context_id,proposal_hash=digest(rendered.blocks),renderer_version='isolated-v1',template_version='isolated-v1',
       blocks=list(rendered.blocks),outcomes=[TaskOutcome(task_id='task_main',execution_state='succeeded',fulfillment_state='answered',reason_codes=[])],
       coverage=context.coverage,session_state='closed',freshness='eod_current',completeness='complete',model_state='disabled',action_ids=[]).model_dump(mode='json')
