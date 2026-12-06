"""One controlled stock pipeline call on the fixed private container.

No authentication substitution, account lookup, user messages or report writes.
All generated material remains on the existing production server.
"""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
WORK=Path('/opt/tradingagents/releases/stock-gemini-e84f51be90b3')
STATE=WORK/'private-state.json'
state=json.loads(STATE.read_text())
assert state.get('runtime_verification',{}).get('runtime_verified')
receipt_path=WORK/'private-stock-real-result.json'
assert not receipt_path.exists(), 'Do not blindly repeat a paid acceptance run'
code=r'''
import asyncio,json,time
from uuid import uuid4
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.llm.stock_gemini import StockGeminiClient
from app.agents.comprehensive_analysis_coordinator import ComprehensiveAnalysisCoordinator
assert settings.stock_analysis_enabled and not settings.ai_enabled
assert not settings.gemini_api_key and not settings.full_analysis_beta_enabled
assert not settings.enable_report_qa and not settings.enable_report_rag
async def main():
 started=time.monotonic();llm=StockGeminiClient(str(uuid4()));usage=[]
 original=llm._inner._answer
 def record(response):
  value=original(response)
  observed=response.usage
  usage.append({'upstream_model':response.model,'total_tokens':getattr(observed,'total_tokens',None)})
  return value
 llm._inner._answer=record
 async with AsyncSessionLocal() as db:
  try:
   result=await asyncio.wait_for(ComprehensiveAnalysisCoordinator(llm).analyze_scoped(db,'CN','000333','comprehensive','zh-CN'),timeout=180)
  finally:
   await db.rollback()
 statuses=result.get('metadata',{}).get('agents',{})
 passed=bool(usage and result.get('report','').strip() and statuses.get('technical',{}).get('status')=='success')
 print(json.dumps({'passed':passed,'validation_kind':'direct_pipeline_no_browser_auth_or_persistence_claim','elapsed_seconds':round(time.monotonic()-started,2),'actual_successful_model_calls':len(usage),'known_usage_tokens':sum(x['total_tokens'] for x in usage if isinstance(x['total_tokens'],int)),'usage':usage,'agents':statuses,'result':result},ensure_ascii=False))
asyncio.run(main())
'''
log=WORK/'private-real-stock.log'
with log.open('xb') as f:
 os.chmod(log,0o600)
 result=subprocess.run(['docker','exec','-i','panxiao-stock-e84f51be90b3-api','/app/.venv/bin/python','-B','-'],input=code.encode(),stdout=subprocess.PIPE,stderr=f,timeout=210)
if result.returncode:
 with log.open('ab') as f:f.write(result.stdout)
 print(json.dumps({'passed':False,'details_kept_on_server':True}));sys.exit(1)
receipt=json.loads(result.stdout.decode().splitlines()[-1])
fd=os.open(receipt_path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
with os.fdopen(fd,'w') as f:json.dump(receipt,f,ensure_ascii=False)
summary={k:v for k,v in receipt.items() if k not in ('result','agents','usage')}
summary['agent_states']={k:v['status'] for k,v in receipt['agents'].items()}
state['real_stock_validation']=summary
fd=os.open(STATE,os.O_WRONLY|os.O_TRUNC,0o600)
with os.fdopen(fd,'w') as f:json.dump(state,f)
print(json.dumps(summary))
sys.exit(0 if receipt['passed'] else 1)
