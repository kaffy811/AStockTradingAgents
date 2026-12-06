from __future__ import annotations
import asyncio
from contextlib import ExitStack
from datetime import timezone
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fixtures.runtime import FrameSource, Clock, MemoryDB, LocalSessionFactory, MASTER, NOW

class CurrentAdapter:
    coverage='orchestrator_and_real_tools_with_synthetic_io; no HTTP/PG/paid model'
    def __init__(self):
        from app.agents import chat_orchestrator as orch
        self.orch=orch
    async def run(self,request):
        from app.agents import chat_request_runtime as runtime
        from app.agents.chat_tools import stock_tools
        from app.services import market_data_provenance as provenance,tushare_eod_gateway as gateway
        from app.services.security_entity_resolver import SecurityEntityResolver
        from app.models.chat import ChatSession
        calls=[];blocked=[];events=[]
        source=FrameSource(request['fixture_profile'],calls)
        owner,session_id=uuid4(),uuid4()
        db=MemoryDB(ChatSession(id=session_id,user_id=owner,status='active',session_metadata={}))
        resolver=SecurityEntityResolver(sample_rows=MASTER)
        news=import_module('app.services.company_news_digest')
        model=Mock(side_effect=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('OFFLINE_MODEL_DISABLED')))
        async def emit(kind,payload):events.append({'kind':kind,'payload':payload})
        async def official(*args,**kw):
            calls.append({'operation':'official_events','arguments':{}})
            return [],'partial','NO_VERIFIED_COMPANY_NEWS'
        async def vendor(endpoint,*args,**kw):
            return await source.vendor(endpoint,args[0] if args else kw.pop('ts_code',''),**kw)
        orch=self.orch
        with ExitStack() as stack:
            for module in (orch,runtime,stock_tools,provenance,gateway,import_module('app.agents.chat_memory')):
                stack.enter_context(patch.object(module,'datetime',Clock))
            for attr,value in [('enable_report_qa',False),('tushare_shared_daily_enabled',False),('agent_executor_mode','legacy'),('ai_enabled',False)]:
                stack.enter_context(patch.object(orch.settings,attr,value))
            # Supply master rows at the resolver's existing injection boundary.
            old=orch.security_entity_resolver
            stack.enter_context(patch.object(old,'_sample_rows',MASTER))
            stack.enter_context(patch('app.llm.factory.get_llm_client',model))
            stack.enter_context(patch('app.core.database.AsyncSessionLocal',LocalSessionFactory(db)))
            # AKShare public scraping is also an external I/O boundary.
            import pandas as pd
            import akshare
            def raw_news(*a,**kw):
                calls.append({'operation':'news.scrape','arguments':{}})
                return pd.DataFrame([],columns=['新闻标题','新闻内容','发布时间','文章来源','新闻链接'])
            stack.enter_context(patch.object(akshare,'stock_news_em',raw_news))
            stack.enter_context(patch.object(stock_tools.stock_data_service,'get_quote_optional',source.quote))
            stack.enter_context(patch.object(stock_tools.stock_data_service,'get_kline_for_agent',source.bars))
            stack.enter_context(patch.object(news.news_data_service,'get_stock_news',source.media))
            stack.enter_context(patch.object(news,'company_news_publication',official))
            cache=gateway.company_v2_snapshot_cache_service
            stack.enter_context(patch.object(cache,'get_swr',AsyncMock(return_value=(None,'miss',None))))
            stack.enter_context(patch.object(cache,'set_swr',AsyncMock()))
            for method,endpoint in [('get_stock_basic','stock_basic'),('get_daily','daily'),('get_daily_basic','daily_basic'),('get_fina_indicator','fina_indicator'),('get_index_daily','index_daily')]:
                async def supply(*a,_endpoint=endpoint,**kw):return await vendor(_endpoint,*a,**kw)
                stack.enter_context(patch.object(gateway.tushare_eod_gateway.client,method,supply))
            outputs=[]
            for query in request['turns']:
                start=len(calls);events.clear()
                try:
                    result=await asyncio.wait_for(orch.process_message(query,db,owner,session_id=session_id,event_callback=emit),timeout=5)
                    metadata=result.metadata or {}
                    output={'query':query,'answer':result.answer,'metadata':metadata,'confirmation':result.confirmation,
                        'calls':calls[start:],'events':list(events),'executed':True}
                except Exception as exc:
                    output={'query':query,'answer':'','metadata':{},'calls':calls[start:],'events':list(events),
                        'executed':False,'adapter_error':type(exc).__name__+':'+str(exc)[:160]}
                outputs.append(output)
                # Persist observed transcripts only, never gold entities or rewrites.
                db.messages += [SimpleNamespace(role='user',content=query),SimpleNamespace(role='assistant',content=output['answer'])]
            return {'candidate':'current','execution_scope':self.coverage,'turns':outputs,
                'model_requests_blocked':model.call_count,'paid_model_calls':0,
                'final_memory':db.session.session_metadata,'fixture_limitations':['No live source permissions are tested.','Market-wide/industry projections and report corpus are not synthesized.','Memory storage is in-process, not PostgreSQL; transactions/ownership are outside this run.']}
