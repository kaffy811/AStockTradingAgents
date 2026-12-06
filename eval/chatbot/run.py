"""Frozen offline baselines. No production imports in the orchestration process."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
from checks import assess

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read_cases():return [json.loads(line) for line in (HERE/'cases.jsonl').read_text().splitlines() if line.strip()]
def verified_source():
    active=json.loads((HERE/'.state/active.json').read_text())
    source=HERE/active['source'];manifest=json.loads((HERE/active['directory']/'manifest.json').read_text())
    for row in manifest['files']:
        p=source/row['path']
        actual=hashlib.sha256(os.readlink(p).encode()).hexdigest() if row['kind']=='symlink' else sha(p)
        if actual!=row['sha256']:raise RuntimeError('FROZEN_SOURCE_CHANGED:'+row['path'])
    return active,source

def project_current(source,answers):
    # Use the frozen frontend transform, not a substitute that hides its leaks.
    script=r"""
import fs from 'node:fs';
const a=JSON.parse(fs.readFileSync(0,'utf8'));
const src=fs.readFileSync(process.argv[1],'utf8');
const url='data:text/javascript;base64,'+Buffer.from(src).toString('base64');
const {publicResearchText}=await import(url);
const listSrc=fs.readFileSync(process.argv[2],'utf8');
const match=listSrc.match(/function stripStandardDisclaimer\(text\) \{([\s\S]*?)\n\}/);
if(!match) throw Error('Frozen frontend disclaimer transform not found');
const strip=new Function('text',match[1]);
process.stdout.write(JSON.stringify(a.map(t=>strip(publicResearchText(t)))));
"""
    result=subprocess.run(['node','--input-type=module','-e',script,
        str(source/'frontend/src/utils/publicResearchText.js'),str(source/'frontend/src/components/chat/ChatMessageList.vue')],
        input=json.dumps(answers,ensure_ascii=False),text=True,capture_output=True,check=True)
    return json.loads(result.stdout)

def fraction(n,d):return {'numerator':n,'denominator':d,'rate':round(n/d,6) if d else None}

def summarize(results,observations):
    routed=[r for r in results if r['route_executed']]
    executed=[r for r in results if r['answer_executed']]
    entity=[r for r in routed if r['entity_applicable']]
    eligible=[r for r in executed if r['answer_eligible_for_empty_rate']]
    nums=[n for r in executed for n in r['numeric_occurrences']]
    return {'requested_cases':len(results),'route_executed':len(routed),'answer_executed':len(executed),
        'not_executed':len(results)-len(executed),
        'task_accuracy':fraction(sum(r['checks']['task'] for r in routed),len(routed)),
        'scope_accuracy':fraction(sum(r['checks']['scope'] for r in routed),len(routed)),
        'routing_joint_accuracy':fraction(sum(r['checks']['task'] and r['checks']['scope'] for r in routed),len(routed)),
        'entity_link_accuracy':fraction(sum(r['checks']['entity'] for r in entity),len(entity)),
        'financial_number_provenance':fraction(sum(n['supported'] for n in nums),len(nums)),
        'empty_answer_rate':fraction(sum(r['empty_answer'] for r in eligible),len(eligible)),
        'internal_term_leak_rate':fraction(sum(r['internal_terms_leaked'] for r in executed),len(executed)),
        'required_points_complete_rate':fraction(sum(r['checks']['required_points'] for r in executed),len(executed)),
        'all_rule_checks_pass':sum(r['case_pass'] for r in results),
        'failures_by_check':dict(Counter(k for r in results for k in r['failed_checks'] if ':' not in k)),
        'task_confusion':dict(Counter(r['expected_task']+' -> '+str(r['observed']['task']) for r in routed)),
        'model_requests_blocked':sum(o.get('model_requests_blocked',0) for o in observations),
        'paid_model_calls':sum(o.get('paid_model_calls',0) for o in observations),
        'io_attempts_blocked':sum(len(o.get('io_violations',[])) for o in observations),
        'llm_judge':{'executed':False,'model':None,'cost':0,'usefulness_score':None},
        'manual_agreement':{'target':0.8,'paired_scores':0,'agreement':None}}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--candidate',choices=['current','v2'],required=True)
    parser.add_argument('--mode',choices=['offline'],default='offline')
    parser.add_argument('--limit',type=int)
    parser.add_argument('--case',action='append')
    parser.add_argument('--output',default='reports/baseline_v1')
    args=parser.parse_args()
    active,source=verified_source()
    cases=read_cases()
    if args.case:cases=[c for c in cases if c['case_id'] in args.case]
    if args.limit:cases=cases[:args.limit]
    if not cases:raise SystemExit('No cases selected')
    requests=[{'case_id':c['case_id'],'fixture_profile':c['fixture_profile'],'turns':c.get('turns') or [c['query']]} for c in cases]
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','EVAL_FROZEN_SOURCE':str(source.resolve())}
    started=time.monotonic()
    proc=subprocess.Popen([sys.executable,str(HERE/'worker.py')],cwd=source,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    stdout,stderr=proc.communicate(json.dumps({'candidate':args.candidate,'requests':requests},ensure_ascii=False),timeout=max(90,len(cases)*7))
    if proc.returncode:raise SystemExit('Candidate worker failed: '+stderr[-2500:])
    observations=[json.loads(line.removeprefix('EVAL_RESULT ')) for line in stdout.splitlines() if line.startswith('EVAL_RESULT ')]
    if len(observations)!=len(cases) or [o['case_id'] for o in observations]!=[c['case_id'] for c in cases]:raise RuntimeError('INCOMPLETE_OBSERVATIONS')
    if args.candidate=='current':
        turns=[t for o in observations for t in o['turns']]
        projected=project_current(source,[t.get('answer','') for t in turns])
        for turn,text in zip(turns,projected):turn['public_answer']=text
    results=[assess(c,o) for c,o in zip(cases,observations)]
    framework_files=sorted(p for p in HERE.rglob('*.py') if '.state' not in p.parts)
    binding={'frozen_source_id':active['source_id'],'cases_sha256':sha(HERE/'cases.jsonl'),
        'master_fixture_sha256':sha(HERE/'fixtures/master.json'),
        'business_policy_sha256':sha(HERE/'business_policy.json'),
        'framework_sha256':hashlib.sha256(''.join(str(p.relative_to(HERE))+sha(p) for p in framework_files).encode()).hexdigest(),
        'configuration':{'models':'disabled','report_qa':False,'source_mode':'synthetic offline','agent_executor_mode':'legacy','database':'in_process_storage_boundary','snapshot_backend':'immutable file copy'},
        'does_not_bind_to_head_alone':True}
    report={'schema':'chatbot_eval_report.v1','candidate':args.candidate,'binding':binding,'elapsed_seconds':round(time.monotonic()-started,3),
        'execution_scope':observations[0].get('execution_scope'),'metrics':summarize(results,observations),
        'results':results,'observations':observations}
    out=HERE/args.output;out.mkdir(parents=True,exist_ok=True)
    name=('preview_' if args.limit or args.case else 'baseline_')+args.candidate
    previous=out/(name+'.json')
    if previous.exists() and not args.limit and not args.case:
        old=json.loads(previous.read_text())
        if old.get('binding')!=binding:
            raise RuntimeError('BASELINE_BINDING_CHANGED: use a new explicitly reviewed output directory; old result retained')
    (out/(name+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    failures=[{'case_id':r['case_id'],'failed_checks':r['failed_checks'],'observed':r['observed']} for r in results if not r['case_pass']]
    (out/(name+'_failures.json')).write_text(json.dumps(failures,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'candidate':args.candidate,'binding':binding,'metrics':report['metrics']},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
