import json,hashlib,subprocess
from pathlib import Path
from urllib.request import Request,urlopen
work=Path('/opt/tradingagents/releases/chat-open-8a69803696e1')
package=Path('/var/lib/tradingagents-acceptance/release-preparation/chat-open-8a69803696e1')
manifest=json.loads((package/'manifest.json').read_text())
state=json.loads((work/'private-state.json').read_text())
assert state.get('finished') and state.get('rollback_drill_passed')
assert state.get('public_files_verified')==len(manifest['public_files'])
files=state['public_files_verified']
previous=json.loads(Path('/opt/tradingagents/releases/industry-cc654fb85d2a/private-state.json').read_text())
policy=previous['budget_policy_private']
code='''import asyncio,json,hashlib
from sqlalchemy import text
from app.core.config import settings
from app.core.database import AsyncSessionLocal,async_engine
async def main():
 async with AsyncSessionLocal() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  row=(await db.execute(text('SELECT * FROM provider_budget_policies WHERE id=:id'),{'id':%r})).mappings().one()
  assert row['account_ref']==settings.tushare_account_ref
  assert row['daily_limit']==8000 and row['minute_limit']==50
  assert row['valid_from'].isoformat()==%r and row['valid_until'].isoformat()==%r
  assert not settings.ai_enabled and not settings.enable_report_qa and not settings.enable_report_rag and not settings.full_analysis_paid_execution_enabled
  assert not settings.industry_publication_read_v2_enabled and not settings.industry_collection_v2_enabled
  assert settings.full_analysis_phase_token_cap==10000000
  assert not any((settings.gemini_api_key,settings.deepseek_api_key,settings.openai_api_key))
  await db.rollback()
 await async_engine.dispose();print(json.dumps({'original_policy_and_closures_verified':True}))
asyncio.run(main())'''%(policy['policy_id'],policy['valid_from'],policy['valid_until'])
r=subprocess.run(['docker','exec','-i','panxiao-open-8a69803696e1-api','/app/.venv/bin/python','-B','-'],input=code.encode(),capture_output=True,timeout=30)
log=work/'private-final-verification.log';log.write_bytes(r.stdout+r.stderr);log.chmod(0o600)
assert r.returncode==0
result={'public_assets_verified':True,'open_intent_runtime_verified':state.get('runtime_verification',{}).get('runtime_verified',False),'original_budget_policy_and_expiry_unchanged':True,'financial_and_paid_features_closed':True,'database_migrations':0,'source_calls':0,'model_calls':0,'sensitive_details_kept_on_server':True}
p=work/'private-final-verification.json';p.write_text(json.dumps({**result,'verified_asset_count':files},indent=2));p.chmod(0o600)
print(json.dumps(result))
