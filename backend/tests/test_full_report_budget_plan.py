"""Pure budgeting simulations, not actual consumption or a dispatch permission."""
from datetime import datetime,timezone
from copy import deepcopy
from pathlib import Path
import json

import pytest
from scripts.plan_full_analysis_acceptance import make_plan,simulate_calls
from tests.test_full_report_analysis import bundle_fixture


def test_sequential_refund_funds_next_call_without_summing_reservations():
 result=simulate_calls(60,[{'reservation':50,'confirmed_usage':10},{'reservation':50,'confirmed_usage':10}])
 assert result['can_dispatch'] and result['charged_or_held']==20 and result['remaining']==40
 assert result['peak_pending']==50
 assert sum(c['reserved'] for c in result['timeline'])==100  # not consumption


def test_unknown_usage_keeps_hold_and_stops_without_the_next_dispatch():
 result=simulate_calls(60,[{'reservation':50,'confirmed_usage':None},{'reservation':1,'confirmed_usage':1}])
 assert not result['can_dispatch'] and result['charged_or_held']==50 and result['remaining']==10
 assert len(result['timeline'])==1 and result['timeline'][0]['refunded']==0


def test_next_pending_hold_is_checked_after_confirmed_settlement():
 result=simulate_calls(60,[{'reservation':50,'confirmed_usage':45},{'reservation':50,'confirmed_usage':10}])
 assert not result['can_dispatch'] and result['next_shortfall']==35


def synthetic_entries():
 registry=json.loads(Path(__file__).parents[1].joinpath('app/services/full_report/beta_pilot_cases.json').read_text())['samples']
 entries=[]
 for sample in registry:
  bundle,_=bundle_fixture();bundle['binding']['pdf_sha256']=sample['pdf_sha256']
  bundle['identity'].update(ts_code=sample['ts_code'],report_year=sample['report_year'],report_type=sample['report_type'])
  bundle['page_ledger']=[{'physical_page':1,'quality_status':'native_text'}]
  # The context/source fixture is synthetic, explicitly not admissible.
  entries.append({'sample_id':sample['sample_id'],'build_id':'a'*64,'bundle':bundle,'data_blockers':['SYNTHETIC_NOT_ACCEPTED']})
 return entries


def test_complete_inventory_keeps_publication_and_private_paths_separate():
 plan=make_plan(synthetic_entries(),{'phase_cap':10000000,'phase_charged_or_held':9526235,'remaining':473765},
                at=datetime(2026,11,13,tzinfo=timezone.utc))
 assert plan['cold_publication_parents']==8 and plan['fixed_questions']==56
 assert plan['zero_model_fixed_questions']==32 and plan['independent_reviews']==16
 assert plan['ordinary_cold_generations']==1 and plan['ordinary_conversation_answers']==2
 assert len({t['task_id'] for t in plan['tasks']})==plan['logical_tasks']
 assert plan['provider_usage_bound']['upper']==65100000
 assert plan['upper_allocation_envelope_shortfall']==64626235
 assert not plan['can_dispatch'] and plan['source_blockers']
 assert plan['new_model_calls']==0 and plan['quota_cap_changed'] is False


def test_missing_or_duplicate_fixed_sample_never_makes_cheaper_plan():
 entries=synthetic_entries();entries[-1]=deepcopy(entries[0])
 with pytest.raises(ValueError,match='ALL_ORIGINAL_EIGHT'):make_plan(entries,{},at=datetime.now(timezone.utc))
