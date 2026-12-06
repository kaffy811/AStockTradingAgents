"""One frozen-source candidate process. All network and filesystem writes denied."""
import os,sys,json,asyncio,logging,traceback
from pathlib import Path

def main():
    source=Path(os.environ['EVAL_FROZEN_SOURCE']).resolve()
    sys.path.insert(0,str(source/'backend'))
    # No credential values from the user's environment are forwarded to providers.
    for key in list(os.environ):
        if any(x in key.upper() for x in ('API_KEY','ACCESS_TOKEN','AUTH_TOKEN','TUSHARE_TOKEN')):
            os.environ[key]=''
    os.environ.update(ENABLE_REPORT_QA='false',AGENT_EXECUTOR_MODE='legacy',AI_ENABLED='false',SECRET_KEY='offline-evaluation-only-not-production-secret',
        DATABASE_URL='postgresql+asyncpg://audit:audit@127.0.0.1:1/audit',REDIS_URL='redis://127.0.0.1:1/15')
    violations=[]
    def guard(event,args):
        if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:
            frames=[{'file':Path(f.filename).name,'function':f.name,'line':f.lineno} for f in traceback.extract_stack() if '/app/' in f.filename][-5:]
            violations.append({'kind':event,'source_frames':frames});raise RuntimeError('EVAL_EXTERNAL_IO_BLOCKED')
        if event=='open':
            path,mode,flags=args
            if (isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and flags & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC)):
                violations.append({'kind':'filesystem_write'});raise RuntimeError('EVAL_CANDIDATE_WRITE_BLOCKED')
    sys.addaudithook(guard)
    logging.disable(logging.CRITICAL)
    from adapters.current import CurrentAdapter
    from adapters.v2 import V2Adapter
    data=json.loads(sys.stdin.read())
    adapter=CurrentAdapter() if data['candidate']=='current' else V2Adapter()
    async def run():
        for request in data['requests']:
            start=len(violations)
            try:result=await adapter.run(request)
            except Exception as exc:
                result={'candidate':data['candidate'],'turns':[],'adapter_error':type(exc).__name__+':'+str(exc)[:200]}
            result.update(case_id=request['case_id'],io_violations=violations[start:])
            print('EVAL_RESULT '+json.dumps(result,ensure_ascii=False,default=str),flush=True)
    asyncio.run(run())

if __name__=='__main__':main()
