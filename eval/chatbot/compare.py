"""Fail on regressions only for comparable, version-matched evaluation runs."""
import argparse,json
from pathlib import Path

HIGHER={'task_accuracy','scope_accuracy','routing_joint_accuracy','entity_link_accuracy','financial_number_provenance','required_points_complete_rate'}
LOWER={'empty_answer_rate','internal_term_leak_rate'}
def compare(a,b):
    for key in ['cases_sha256','master_fixture_sha256','business_policy_sha256','framework_sha256','configuration']:
        if a['binding'][key]!=b['binding'][key]:raise ValueError('INCOMPARABLE_BINDING:'+key)
    if a['execution_scope']!=b['execution_scope']:raise ValueError('INCOMPARABLE_EXECUTION_SCOPE')
    differences={};regressions=[];not_comparable=[]
    for key in sorted(HIGHER|LOWER):
        x,y=a['metrics'][key],b['metrics'][key]
        if x['rate'] is None or y['rate'] is None:
            not_comparable.append(key);continue
        # Empty/leak rates depend on execution coverage. Never claim improvement
        # by silently dropping hard cases from their denominator.
        if key in LOWER and (a['metrics']['answer_executed']!=b['metrics']['answer_executed'] or x['denominator']!=y['denominator']):
            not_comparable.append(key);continue
        delta=y['rate']-x['rate'];differences[key]=delta
        if (delta<0 if key in HIGHER else delta>0):regressions.append(key)
    return {'regressions':regressions,'deltas':differences,'not_comparable':not_comparable,
        'requires_explanation_before_continuing':bool(regressions),'passed':not regressions and not not_comparable}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--baseline',required=True);p.add_argument('--candidate',required=True);args=p.parse_args()
    result=compare(json.loads(Path(args.baseline).read_text()),json.loads(Path(args.candidate).read_text()))
    print(json.dumps(result,ensure_ascii=False,indent=2));raise SystemExit(0 if result['passed'] else 1)
