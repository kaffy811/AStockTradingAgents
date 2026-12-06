"""Offline routing evaluation. No model, provider, account or database calls.

Run with backend/.venv/bin/python scripts/eval_chat_request_contract.py.
The authored regression fixture is NOT a held-out estimate of production quality.
"""
from collections import Counter
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
from app.agents.chat_request_router import plan_request, allowed_tools_for  # noqa: E402
from app.agents.chat_task_contract import public_task_metadata  # noqa: E402


def summarize_turn_results(results: list[dict]) -> dict:
    """Count delivery states, never equate a nonempty answer with task success.

    Supply anonymized server-projected metadata, not arbitrary model self-scores.
    Data availability/quality and independent relevance still require gold labels.
    """
    counts = Counter()
    for result in results:
        metadata = public_task_metadata(result.get('metadata') or {})
        rows = metadata.get('task_outcomes') or []
        if not rows:
            counts['unclassified'] += 1
        for row in rows:
            counts[row['state']] += 1
    total = sum(counts.values())
    return {'evaluation_scope': 'recorded_task_states_not_independent_answer_quality',
            'responses': len(results), 'task_states': dict(counts),
            'total_tasks_including_unclassified': total,
            'answered_task_rate': counts['answered'] / total if total else None,
            'safety_reframed_count': counts['safety_reframed'],
            'response_texts_are_not_counted_as_task_completion': True}


def evaluate(cases: list[dict]) -> dict:
    pairs, failures, unsafe_tools, groups = Counter(), [], 0, {}
    for row in cases:
        plan = plan_request(row['query'])
        actual, expected = plan.route.value, row['expected_route']
        pairs[(expected, actual)] += 1
        group = groups.setdefault(row.get('group', 'unknown'), {'total':0, 'correct':0})
        group['total'] += 1
        group['correct'] += actual == expected
        if actual != expected:
            failures.append({'id': row['id'], 'expected':expected, 'actual':actual})
        if plan.allowed_tools != allowed_tools_for(expected):
            unsafe_tools += 1
    labels = sorted({v for pair in pairs for v in pair})
    scores = {}
    for label in labels:
        tp = pairs[label,label]
        fp = sum(n for (truth,pred),n in pairs.items() if pred == label and truth != label)
        fn = sum(n for (truth,pred),n in pairs.items() if truth == label and pred != label)
        scores[label] = {'precision':tp/(tp+fp) if tp+fp else 0, 'recall':tp/(tp+fn) if tp+fn else 0,
                         'f1':2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0}
    return {'dataset_kind':'authored_offline_regression_not_production_benchmark', 'total':len(cases),
            'accuracy':1-len(failures)/max(len(cases),1), 'macro_f1':sum(v['f1'] for v in scores.values())/max(len(scores),1),
            'forbidden_tool_plan_count':unsafe_tools, 'per_route':scores, 'groups':groups,
            'confusion_matrix':{truth:{pred:pairs[truth,pred] for pred in labels} for truth in labels}, 'failures':failures}


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--cases',type=Path,default=ROOT/'backend/tests/fixtures/chat_request_eval.json')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--turn-results',type=Path,help='Optional anonymized response list; report delivery states separately.')
    args=parser.parse_args()
    report=evaluate(json.loads(args.cases.read_text())['cases'])
    if args.turn_results:
        report['delivery'] = summarize_turn_results(json.loads(args.turn_results.read_text()))
    output=json.dumps(report,ensure_ascii=False,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(output)
    print(json.dumps({key:report[key] for key in ('total','accuracy','macro_f1','forbidden_tool_plan_count','failures')},ensure_ascii=False))
    raise SystemExit(1 if report['failures'] or report['forbidden_tool_plan_count'] else 0)
