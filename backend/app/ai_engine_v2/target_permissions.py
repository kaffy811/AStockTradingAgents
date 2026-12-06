"""Reviewable R3 grants for the frozen owner/case. Never applies SQL itself."""
from __future__ import annotations

import re
from uuid import UUID


def target_runtime_grants(role: str, *, owner: UUID, conversation: UUID,
                          snapshot: UUID, capture: UUID, policy: UUID) -> str:
    if not re.fullmatch(r'pxr3_[a-z0-9_]{1,48}',role):
        raise ValueError('TARGET_RUNTIME_ROLE_INVALID')
    if not all(isinstance(value,UUID) for value in (owner,conversation,snapshot,capture,policy)):
        raise ValueError('TARGET_SCOPE_UUID_REQUIRED')
    q='"'+role+'"'
    lines=[f'GRANT USAGE ON SCHEMA public,ai_v2 TO {q};',
        f'GRANT SELECT(id) ON public.app_users TO {q};',
        f'GRANT SELECT ON public.chat_sessions,ai_v2.data_snapshots,ai_v2.beta_source_captures,ai_v2.trial_policies,ai_v2.trial_usage,ai_v2.target_model_domain TO {q};',
        f'GRANT UPDATE(status) ON public.chat_sessions TO {q};',
        f'GRANT SELECT,INSERT ON ai_v2.turn_requests,ai_v2.conversation_state,ai_v2.dispatch_outbox,ai_v2.outbox,ai_v2.answer_commits,ai_v2.trial_calls,ai_v2.model_call_reservations TO {q};',
        f'GRANT UPDATE(revision,active_scope,active_symbol,state,expires_at) ON ai_v2.conversation_state TO {q};',
        f'GRANT UPDATE(execution_status,answer_completeness,model_status) ON ai_v2.turn_requests TO {q};',
        f'GRANT UPDATE(claim_token,dispatched_at,completed_at) ON ai_v2.dispatch_outbox TO {q};',
        f'GRANT UPDATE(halted,halt_reason) ON ai_v2.trial_policies TO {q};',
        f'GRANT UPDATE(calls,tokens,cost_fen) ON ai_v2.trial_usage TO {q};',
        f'GRANT UPDATE(status,counted_input,dispatched_at,raw_response,raw_sha256,usage,error_code,settled_at) ON ai_v2.trial_calls TO {q};',
        f'GRANT UPDATE(status,actual_tokens) ON ai_v2.model_call_reservations TO {q};',
        f'GRANT EXECUTE ON FUNCTION ai_v2.target_trial_identity() TO {q};']
    def policy_sql(table: str, condition: str, command: str='ALL') -> None:
        lines.append(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;')
        suffix=(' USING('+condition+')' if command=='SELECT' else ' USING('+condition+') WITH CHECK('+condition+')')
        lines.append(f'CREATE POLICY r3_case_scope ON {table} FOR {command} TO {q}{suffix};')
    policy_sql('public.chat_sessions',f"id='{conversation}'::uuid AND user_id='{owner}'::uuid")
    policy_sql('ai_v2.data_snapshots',f"snapshot_id='{snapshot}'::uuid",'SELECT')
    policy_sql('ai_v2.beta_source_captures',f"capture_id='{capture}'::uuid AND owner_id='{owner}'::uuid",'SELECT')
    for table in ('turn_requests','conversation_state'):
        policy_sql('ai_v2.'+table,f"owner_id='{owner}'::uuid AND conversation_id='{conversation}'::uuid")
    for table in ('dispatch_outbox','outbox','answer_commits','model_call_reservations'):
        condition=f"EXISTS(SELECT 1 FROM ai_v2.turn_requests t WHERE t.run_id={table}.run_id AND t.owner_id='{owner}'::uuid AND t.conversation_id='{conversation}'::uuid)"
        policy_sql('ai_v2.'+table,condition)
    for table,column in (('trial_policies','id'),('trial_usage','policy_id'),('trial_calls','policy_id'),('target_model_domain','policy_id')):
        policy_sql('ai_v2.'+table,f"{column}='{policy}'::uuid")
    return '\n'.join(lines)+'\n'
