"""Existing V2 route/local delivery only. Never invent a V2 market runtime."""
from datetime import datetime,timedelta,timezone
from uuid import uuid4
from fixtures.runtime import MASTER,NOW

class V2Adapter:
    coverage='real L1 router and local_response renderer only; no PG/full market runtime'
    async def run(self,request):
        from app.ai_engine_v2.router import MasterEntity,MasterIndex,ConversationState,l1_route
        from app.ai_engine_v2.local_responses import supports,build
        master=MasterIndex(tuple(MasterEntity('CN/'+r['exchange']+'/'+r['symbol'],r['short_name'],'instrument',
            tuple([r['symbol'],r['symbol']+('.SH' if r['exchange']=='SSE' else '.SZ'),*r['aliases']]),
            datetime(2020,1,1,tzinfo=timezone.utc),datetime(2035,1,1,tzinfo=timezone.utc)) for r in MASTER),version='synthetic_eval_master')
        state=ConversationState();outputs=[]
        for query in request['turns']:
            try:
                plan=l1_route(query,master,state,now=NOW)
                item={'query':query,'route_plan':plan.model_dump(mode='json'),'calls':[],'metadata':{},'answer':'',
                    'executed':False,'route_executed':True}
                if supports(plan):
                    try:
                        _,answer,archive=build(run=uuid4(),owner=uuid4(),request_hash='synthetic_eval_request',query=query,plan=plan,
                            master=master,as_of=NOW,answer_id=str(uuid4()),quote_enabled=False)
                        item.update(executed=True,answer='\n\n'.join(b.text for b in answer.blocks),metadata=answer.model_dump(mode='json'),archive=archive)
                    except Exception as exc:
                        item['adapter_error']=type(exc).__name__+':'+str(exc)[:160]
                        item['not_executed_reason']='V2_LOCAL_DELIVERY_REJECTED_EXISTING_PLAN'
                else:
                    item['not_executed_reason']='V2_FULL_RUNTIME_NOT_BOUND: requires isolated PostgreSQL/ai_v2 schema, owner session, admitted snapshot and publication adapter'
                task=plan.tasks[0] if plan.tasks else None
                # Consume only the candidate's own emitted state, never expected history.
                state=ConversationState(revision=plan.context_revision,active_symbol=plan.active_symbol,active_scope=plan.active_scope,
                    last_intent=task.intent if task else None,horizon_count=task.horizon.count if task else None,
                    expires_at=NOW+timedelta(minutes=30),horizon_basis=task.horizon.basis if task else 'latest_published_close',
                    top_k=task.top_k if task else None,direction=task.direction if task else None)
            except Exception as exc:
                item={'query':query,'answer':'','metadata':{},'calls':[],'executed':False,'route_executed':False,'adapter_error':type(exc).__name__+':'+str(exc)[:160]}
            outputs.append(item)
        return {'candidate':'v2','execution_scope':self.coverage,'turns':outputs,'paid_model_calls':0,'model_requests_blocked':0,
            'fixture_limitations':['This is a component baseline, not mounted HTTP/PG/market/financial execution.','Market-task answers are not executed; blank placeholders are not graded as model failures.']}
