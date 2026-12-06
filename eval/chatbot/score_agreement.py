"""Offline comparison of already approved/scored files; never calls a model."""
import argparse
import json
from pathlib import Path

def compare(manual,judge):
    def keyed(rows):
        out={}
        for r in rows:
            key=(r['case_id'],r.get('candidate','current'))
            if key in out:raise ValueError('DUPLICATE_SCORE')
            if r.get('score') is not None and (type(r['score']) is not int or not 1<=r['score']<=5):raise ValueError('INVALID_SCORE')
            out[key]=r
        return out
    a,b=keyed(manual),keyed(judge)
    pairs=[(r['score'],b[k]['score']) for k,r in a.items() if r.get('score') is not None and k in b and b[k].get('score') is not None]
    n=len(pairs)
    return {'paired_scores':n,'required_pairs':30,'target':0.8,
        'primary_agreement_definition':'both classify useful iff score >= 4',
        'agreement':sum((x>=4)==(y>=4) for x,y in pairs)/n if n else None,
        'exact_ordinal_agreement':sum(x==y for x,y in pairs)/n if n else None,
        'within_one_secondary':sum(abs(x-y)<=1 for x,y in pairs)/n if n else None,
        'target_met':(sum((x>=4)==(y>=4) for x,y in pairs)/n>=0.8) if n>=30 else None,
        'model_executed_by_this_script':False}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--manual',required=True);p.add_argument('--judge',required=True);a=p.parse_args()
    def read(path):return [json.loads(x) for x in Path(path).read_text().splitlines() if x.strip()]
    print(json.dumps(compare(read(a.manual),read(a.judge)),ensure_ascii=False,indent=2))
