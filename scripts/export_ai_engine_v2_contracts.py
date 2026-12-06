"""Export only schemas/OpenAPI; no app startup, DB, model or provider imports."""
import json
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI,Depends,HTTPException
from fastapi.security import HTTPBearer
from app.ai_engine_v2.api import TurnStatus,build_router
from app.ai_engine_v2.claims import AnswerEnvelope,AnswerProposal,EvidenceContext,RoutePlan
from app.ai_engine_v2.contracts import BreadthStats,StandardDataPacket,ChatRequest,ScreenParseRequest,RiskSimulationRequest
from app.ai_engine_v2.screener import ScreenDSL
from app.ai_engine_v2.source_packets import QuoteSnapshotRequest

ROOT=Path(__file__).resolve().parents[1]/'docs/implementation/ai-engine-v2'
security=HTTPBearer()
async def auth(credentials=Depends(security))->UUID:
    raise HTTPException(401)

class Unconfigured:
    pass

if __name__=='__main__':
    for cls in (AnswerEnvelope,AnswerProposal,EvidenceContext,RoutePlan,TurnStatus,BreadthStats,StandardDataPacket[dict],ChatRequest,ScreenParseRequest,RiskSimulationRequest,ScreenDSL,QuoteSnapshotRequest):
        schema=cls.model_json_schema();schema['$schema']='https://json-schema.org/draft/2020-12/schema'
        (ROOT/'schemas'/f'{cls.__name__.replace("[dict]", "")}.schema.json').write_text(json.dumps(schema,ensure_ascii=False,indent=2)+'\n')
    app=FastAPI(title='盘晓AI Engine V2 Chat foundation',version='2.0-r33-unreleased')
    app.include_router(build_router(Unconfigured(),auth))
    schema=app.openapi();schema['info']['description']='Unregistered; zero-model PG quote slice verified in isolation. Real source/budget/production adapters not accepted.'
    (ROOT/'openapi-chat.json').write_text(json.dumps(schema,ensure_ascii=False,indent=2)+'\n')
