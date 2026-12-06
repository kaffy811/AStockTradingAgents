"""Zero-provider complete task inventory + sequential quota-envelope preflight.

Bounds are NOT a new usage forecast: dynamic generations are unknown before a
real run. Keep cold publication parents separate from private user generation,
16 independent reviews on their separate resource ledger, and all 56 questions.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib,json,logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core.config import settings
from app.services.full_report.analysis_contracts import MODULE_IDS
from app.services.full_report.analysis_engine import unit_messages
from app.services.full_report.analysis_model import request_envelope,reservation_size,_limit
from app.services.full_report.execution_limits import output_limits
from app.services.full_report.followup_boundaries import decision
from app.services.full_report.content_readiness import TOPICS
from app.services.full_report.quarter_scope import limitations
from app.services.full_report.parser import digest
from app.services.full_report.reviews import ReviewError

log=logging.getLogger(__name__)
MAX_CALL_RESERVATION=300000


def simulate_calls(available:int,calls:list[dict[str,Any]]) -> dict[str,Any]:
    """Settle before the next reservation. Never add all sequential holds as usage."""
    balance,used,peak=available,0,0;timeline=[]
    for index,call in enumerate(calls):
        reserve=call['reservation'];usage=call.get('confirmed_usage')
        if type(reserve) is not int or reserve<0 or (usage is not None and (type(usage) is not int or not 0<=usage<=reserve)):
            raise ValueError('INVALID_SEQUENTIAL_BUDGET_INPUT')
        if reserve>balance:
            return {'can_dispatch':False,'reason':'NEXT_RESERVATION_NOT_FUNDED','timeline':timeline,
                    'charged_or_held':used,'remaining':balance,'next_shortfall':reserve-balance,'peak_pending':peak}
        balance-=reserve;peak=max(peak,reserve)
        if usage is None:
            timeline.append({'index':index,'reserved':reserve,'charged_or_held':reserve,'refunded':0,'outcome':'unknown_stop'})
            return {'can_dispatch':False,'reason':'UNKNOWN_USAGE_STOP','timeline':timeline,
                    'charged_or_held':used+reserve,'remaining':balance,'next_shortfall':0,'peak_pending':peak}
        balance+=reserve-usage;used+=usage
        timeline.append({'index':index,'reserved':reserve,'charged_or_held':usage,'refunded':reserve-usage,'outcome':'confirmed'})
    return {'can_dispatch':True,'reason':'HYPOTHETICAL_SEQUENCE_FUNDED_NOT_EXECUTED','timeline':timeline,
            'charged_or_held':used,'remaining':balance,'next_shortfall':0,'peak_pending':peak}


def make_plan(entries:list[dict[str,Any]],ledger:dict[str,Any],*,at:datetime) -> dict[str,Any]:
    registry=json.loads(Path(__file__).parents[1].joinpath('app/services/full_report/beta_pilot_cases.json').read_text())['samples']
    expected={s['sample_id']:s for s in registry};provided={e['sample_id']:e for e in entries}
    if len(entries)!=8 or len(provided)!=8 or provided.keys()!=expected.keys():
        raise ValueError('ALL_ORIGINAL_EIGHT_REQUIRED_NO_DUPLICATES')
    if (ledger['phase_cap']!=10000000 or ledger['phase_charged_or_held']+ledger['remaining']!=ledger['phase_cap']):
        raise ValueError('UNCHANGED_CUMULATIVE_LEDGER_REQUIRED')
    tasks=[];source_blockers=[];context_blockers=[]
    run_cap=_limit('FULL_ANALYSIS_RUN_TOKENS',2000000)
    order=['000333.SZ-2025-q3']+sorted(expected.keys()-{'000333.SZ-2025-q3'})
    for sid in order:
        entry=provided[sid];bundle=entry['bundle'];sample=expected[sid]
        if bundle.get('binding',{}).get('pdf_sha256')!=sample['pdf_sha256']:
            raise ValueError('FIXED_ORIGINAL_HASH_MISMATCH')
        source_blockers.extend([{'sample_id':sid,'code':c} for c in entry.get('data_blockers',[])])
        current={**bundle,'execution_limits':{'run_tokens':run_cap,'output_tokens':output_limits()}}
        run=SimpleNamespace(provider='gemini',model=settings.gemini_model,input_bundle=current)
        units=[]
        for unit in current['units']:
            request,_,_=request_envelope(run,'unit:'+unit['unit_id'],unit_messages(current,unit))
            raw_estimate=len(json.dumps(request,ensure_ascii=False,sort_keys=True).encode())+request['max_tokens']*2+2048
            try:estimate=reservation_size(request)
            except ReviewError as exc:
                estimate=raw_estimate;context_blockers.append({'sample_id':sid,'unit_id':unit['unit_id'],'code':exc.code})
            units.append({'call_key':'unit:'+unit['unit_id'],'request_sha256':digest(request),
                          'reservation_tokens':estimate,'output_limit':request['max_tokens'],
                          'known_actual_usage':False,'source_chars':sum(len(s['text']) for s in unit['segments'])})
        scope=limitations(bundle)
        active=[m for m in MODULE_IDS if not all(f'{t.module}.{t.key}' in scope for t in TOPICS if t.module==m)]
        # Unknown support groups split by bytes and max16 claims; never pretend
        # batching guarantees fewer calls or a fixed token saving.
        stages={'unit_generation':{'minimum':len(units),'maximum':len(units)},
                'unit_support':{'minimum':0,'maximum':5*len(units)},
                'chapter_generation':{'minimum':len(active),'maximum':len(active)},
                'initial_chapter_support':{'minimum':1,'maximum':5*len(active)},
                'bounded_repair_and_support':{'minimum':0,'maximum':6*len(active)},
                'synthesis':{'minimum':1,'maximum':1},'synthesis_support':{'minimum':1,'maximum':4}}
        min_calls=sum(s['minimum'] for s in stages.values());max_calls=sum(s['maximum'] for s in stages.values())
        parent={'task_id':'parent:'+sid,'sample_id':sid,'kind':'cold_publication_parent','execution_path':'internal_admin',
                'reuse_for_stages':[1,2] if sid=='000333.SZ-2025-q3' else [2],
                'build_id':entry['build_id'],'input_sha256':digest(current),'pdf_sha256':sample['pdf_sha256'],
                'physical_pages':len(bundle['page_ledger']),'source_spans':sum(len(u['segments']) for u in bundle['units']),
                'work_units':len(units),'registered_facts':len(bundle['facts']),'stages':stages,'exact_unit_requests':units,
                'runtime_call_cap':150,'bounded_branch_calls':max_calls,'registered_retry_extra_reservations_maximum':2,
                'conditional_quality_completeness_not_guaranteed':max_calls>150,
                'quota_ledger':'single_gemini_phase','usage_bound':{'lower':min_calls,'upper':run_cap},
                'usage_bound_basis':'cold success has positive usage per required call; upper is frozen per-run budget, NOT expected consumption',
                'maximum_single_pending':max([MAX_CALL_RESERVATION,*[u['reservation_tokens'] for u in units]]),
                'execution_status':'planned_not_executed','cold_required':True}
        tasks.append(parent)
        for qid,question in sample['followups'].items():
            boundary=decision({**bundle,'followup':{'question':question,'parent_run_id':'plan-only',
                'snapshot_sha256':'0'*64}},at=at)
            zero=boundary is not None
            tasks.append({'task_id':f'fixed:{sid}:{qid}','sample_id':sid,'kind':'fixed_followup','question_id':qid,
                'question_sha256':digest(question),'execution_path':'internal_admin_same_parent_owner',
                'parent_task_id':parent['task_id'],'quota_ledger':'single_gemini_phase',
                'model_calls_bound':{'minimum':0 if zero else 2,'maximum':0 if zero else 8},
                'zero_model_boundary':zero,'boundary_type':boundary['type'] if zero else 'model_answer_and_support',
                'usage_bound':{'lower':0 if zero else 2,'upper':0 if zero else run_cap},
                'maximum_single_pending':0 if zero else MAX_CALL_RESERVATION,
                'execution_status':'planned_not_executed','requires_actual_api_result':True})
        for discipline in ('technical','financial'):
            tasks.append({'task_id':f'review:{sid}:{discipline}','sample_id':sid,'kind':'independent_review',
                'parent_task_id':parent['task_id'],'discipline':discipline,'execution_path':'separate_independent_context',
                'quota_ledger':'external_independent_ai_resource_not_gemini_phase',
                'planning_allowance_tokens':300000,'allowance_is_not_observed_charge':True,
                'execution_status':'planned_not_executed','external_resource_metering_required':True})
    # Private run cannot be promoted into a publication; do not change owner or role.
    for qid in (1,2):
        tasks.append({'task_id':f'ordinary:publication-question:{qid}','sample_id':'000333.SZ-2025-q3',
          'kind':'ordinary_user_followup','execution_path':'user_publication_questions',
          'conversation_previous_task_id':None if qid==1 else 'ordinary:publication-question:1',
          'quota_ledger':'single_gemini_phase','usage_bound':{'lower':2,'upper':settings.full_analysis_user_followup_tokens},
          'maximum_single_pending':min(MAX_CALL_RESERVATION,settings.full_analysis_user_followup_tokens),'execution_status':'planned_not_executed'})
    tasks.append({'task_id':'ordinary:cold-generation','sample_id':'000333.SZ-2025-q3','kind':'ordinary_user_cold_generation',
      'execution_path':'user_private_jobs','cannot_reuse_publication_parent':True,'quota_ledger':'single_gemini_phase',
      'usage_bound':{'lower':next(t['usage_bound']['lower'] for t in tasks if t['task_id']=='parent:000333.SZ-2025-q3'),
                     'upper':settings.full_analysis_user_run_tokens},
      'maximum_single_pending':MAX_CALL_RESERVATION,'execution_status':'planned_not_executed','cold_required':True})
    for check in ('owner_isolation','cross_report_scope','same_key_recovery','cancel_before_dispatch',
                  'quota_rejection','missing_original','history_refresh','h2_application_rollback'):
        tasks.append({'task_id':'runtime:'+check,'kind':'target_runtime_control','execution_path':'authenticated_target_no_provider_or_fault_injection',
          'quota_ledger':'single_gemini_phase','usage_bound':{'lower':0,'upper':0},'maximum_single_pending':0,
          'execution_status':'planned_not_executed','not_a_real_model_generation':True})
    provider=[t for t in tasks if t['quota_ledger']=='single_gemini_phase']
    lower=sum(t['usage_bound']['lower'] for t in provider);upper=sum(t['usage_bound']['upper'] for t in provider)
    available=ledger['remaining'];timeline=[];envelope_available=available
    for t in provider:
        funded=t['usage_bound']['upper']<=envelope_available and t['maximum_single_pending']<=envelope_available
        timeline.append({'task_id':t['task_id'],'funding_before':envelope_available,
            'maximum_single_pending':t['maximum_single_pending'],'usage_upper_allocation':t['usage_bound']['upper'],
            'upper_envelope_funded':funded,'quality_envelope_shortfall':max(0,t['usage_bound']['upper']-envelope_available),
            'dispatch_permitted':False})
        if funded:envelope_available-=t['usage_bound']['upper']
    reasons=[]
    if source_blockers:reasons.append('FIXED_SOURCE_ADMISSION_BLOCKED')
    if context_blockers:reasons.append('EXACT_UNIT_CONTEXT_BOUND_EXCEEDED')
    if upper>available:reasons.append('COMPLETE_CONSERVATIVE_USAGE_ENVELOPE_NOT_FUNDED')
    reasons += ['CURRENT_OPTIMIZED_USAGE_NOT_MEASURED','INDEPENDENT_REVIEW_RESOURCE_METERING_PENDING','FRESH_TARGET_LEDGER_REQUIRED']
    return {'version':'complete-three-stage-budget-plan-v1','at_utc':at.isoformat(),'tasks':tasks,'logical_tasks':len(tasks),
      'cold_publication_parents':8,'fixed_questions':56,'zero_model_fixed_questions':sum(t.get('zero_model_boundary',False) for t in tasks),
      'independent_reviews':16,'ordinary_cold_generations':1,'ordinary_conversation_answers':2,
      'provider_usage_bound':{'lower':lower,'upper':upper,'unit':'tokens','meaning':'bounded quota-allocation envelope, NOT an expected-use forecast or requested increase'},
      'maximum_single_pending_reservation':max(t['maximum_single_pending'] for t in provider),
      'sequential_pending_is_not_summed_as_usage':True,'external_review_allowance':{'tokens':4800000,'ledger':'separate_external_resource','actual_charge_not_measured':True},
      'phase_cap':ledger['phase_cap'],'last_charged_or_held':ledger['phase_charged_or_held'],'last_remaining':available,
      'upper_allocation_envelope_shortfall':max(0,upper-available),'not_an_accurate_required_budget_increase':True,
      'source_blockers':source_blockers,'context_blockers':context_blockers,'upper_envelope_timeline':timeline,
      'stop_conditions':['source_or_budget_preflight_fails','parent_partial_or_critical_finding','provider_payment_or_unknown_usage',
                         'authority_DB_binding_changes','unregistered_retry_or_out_of_plan_regeneration'],
      'can_dispatch':False,'blocking_reasons':reasons,'new_model_calls':0,'quota_cap_changed':False,
      'private_publication_reuse':'forbidden by current user_access and owner publication contract; explicitly budgeted separately'}


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--bundles',type=Path,required=True)
    parser.add_argument('--ledger',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    try:
        entries=json.loads(args.bundles.read_text())['entries'];ledger=json.loads(args.ledger.read_text())
        plan=make_plan(entries,ledger,at=datetime.now(timezone.utc))
        plan['input_bundles_sha256']=hashlib.sha256(args.bundles.read_bytes()).hexdigest()
        with args.output.open('x') as target:json.dump(plan,target,ensure_ascii=False,indent=2)
        print(json.dumps({k:plan[k] for k in ('logical_tasks','provider_usage_bound','last_remaining','upper_allocation_envelope_shortfall','can_dispatch','new_model_calls')}))
        return 0
    except Exception as exc:
        log.error('Offline budget planning stopped type=%s',type(exc).__name__)
        return 1


if __name__=='__main__':raise SystemExit(main())
