"""Prepare thirty unscored human items. No model judge is implemented or called."""
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent

def main():
    cases=[json.loads(x) for x in (HERE/'cases.jsonl').read_text().splitlines() if x]
    report=json.loads((HERE/'reports/baseline_v1/baseline_current.json').read_text())
    observations={o['case_id']:o for o in report['observations']}
    selected=[]
    def add(cid):
        if cid not in selected and len(selected)<30:selected.append(cid)
    for c in cases:
        if any(t.startswith('original_f') for t in c['tags']):add(c['case_id'])
    for task in sorted({c['expected_task'] for c in cases}):
        for c in [c for c in cases if c['expected_task']==task][:2]:add(c['case_id'])
    for cid in ['M01','M06','M12','M15','M20','E01','E03','E07','E09','E15']:add(cid)
    assert len(selected)==30
    rows=[];md=['# 30条人工有用性评分（尚未评分）','','仅评切题、完整、易懂；数值真值由程序检查。所有行情为合成夹具。',
        '','评分：1未回答；2只沾边；3部分有用但缺重要内容；4切题且覆盖主要诉求；5解释清楚且包括必要反例和核对办法。',
        '','主一致率预先定义为人工与独立Judge是否同判“有用”（分数≥4）。另报原始分数完全一致率；至少30个真实配对后才判断是否达到80%。','']
    for i,cid in enumerate(selected,1):
        c=next(c for c in cases if c['case_id']==cid);o=observations[cid];t=o['turns'][-1] if o.get('turns') else {}
        answer=t.get('public_answer',t.get('answer',''))
        rows.append({'case_id':cid,'candidate':'current','score':None,'reviewer':None,'notes':'','source_id':report['binding']['frozen_source_id']})
        md += [f'## {i}. {cid}', '', '**对话：** '+ ' → '.join(c.get('turns')or[c['query']]),'', '**实际回答：**','',answer or '（本次未执行成功，没有答案；不得填造答案）','','人工评分：____ / 5；理由：____','']
    (HERE/'reports/manual_review_30.md').write_text('\n'.join(md)+'\n')
    for filename in ['manual_scores.template.jsonl','judge_scores.template.jsonl']:
        (HERE/'reports'/filename).write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows))
    print('Prepared 30 unscored items. LLM Judge execution remains disabled.')

if __name__=='__main__':main()
