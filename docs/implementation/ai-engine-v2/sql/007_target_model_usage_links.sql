-- R47-01. Explicit isolated-target upgrade AFTER 003/006, never startup DDL.
-- No refund/reconciliation of existing data. Reject inconsistent history.
BEGIN;
DO $$
BEGIN
 IF EXISTS (
  SELECT 1 FROM ai_v2.model_call_reservations m
  LEFT JOIN ai_v2.trial_calls c ON c.call_id=m.call_id
  WHERE c.call_id IS NULL OR m.run_id<>c.run_id OR m.call_number<>1
   OR m.request_hash<>c.request_sha256 OR m.budget_reservation_id<>c.call_id
   OR m.input_tokens<>c.reserved_tokens-c.output_limit OR m.output_reserved<>c.output_limit
   OR NOT ((m.status='reserved' AND c.status IN ('reserved','counting'))
       OR (m.status='dispatched' AND c.status='dispatched')
       OR (m.status='settled' AND c.status='settled')
       OR (m.status='unknown_hold' AND c.status IN ('unknown_hold','rejected')))
   OR (m.status='settled' AND (
     c.status<>'settled' OR m.actual_tokens IS NULL OR m.actual_tokens<=0
     OR c.raw_response#>>'{usageMetadata,totalTokenCount}' IS NULL
     OR to_jsonb(m.actual_tokens) IS DISTINCT FROM c.raw_response#>'{usageMetadata,totalTokenCount}'
     OR c.usage->'provider_usage' IS DISTINCT FROM c.raw_response->'usageMetadata'))
   OR (m.status<>'settled' AND m.actual_tokens IS NOT NULL)
 ) THEN RAISE EXCEPTION 'TARGET_USAGE_HISTORY_REQUIRES_REVIEW'; END IF;
END $$;

CREATE FUNCTION ai_v2.target_model_link_transition() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE receipt ai_v2.trial_calls%ROWTYPE;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'TARGET_MODEL_LINK_NO_DELETE'; END IF;
 IF TG_OP='UPDATE' THEN
  IF OLD.status IN ('settled','unknown_hold','cancelled_confirmed') THEN
   RAISE EXCEPTION 'TARGET_MODEL_LINK_TERMINAL'; END IF;
  IF (to_jsonb(NEW)-ARRAY['status','actual_tokens']) IS DISTINCT FROM
     (to_jsonb(OLD)-ARRAY['status','actual_tokens']) THEN
   RAISE EXCEPTION 'TARGET_MODEL_LINK_INPUT_IMMUTABLE'; END IF;
  IF NOT ((OLD.status='reserved' AND NEW.status IN ('dispatched','unknown_hold'))
       OR (OLD.status='dispatched' AND NEW.status IN ('settled','unknown_hold'))) THEN
   RAISE EXCEPTION 'TARGET_MODEL_LINK_TRANSITION_INVALID'; END IF;
 ELSIF NEW.status<>'reserved' OR NEW.actual_tokens IS NOT NULL THEN
  RAISE EXCEPTION 'TARGET_MODEL_LINK_INITIAL_STATE_INVALID';
 END IF;
 SELECT c.* INTO receipt FROM ai_v2.trial_calls c
  JOIN ai_v2.target_model_domain d ON d.policy_id=c.policy_id
  WHERE c.call_id=NEW.call_id;
 IF NOT FOUND OR NEW.run_id<>receipt.run_id OR NEW.call_number<>1
  OR NEW.request_hash<>receipt.request_sha256 OR NEW.budget_reservation_id<>receipt.call_id
  OR NEW.input_tokens<>receipt.reserved_tokens-receipt.output_limit
  OR NEW.output_reserved<>receipt.output_limit THEN
  RAISE EXCEPTION 'TARGET_MODEL_LINK_RECEIPT_MISMATCH'; END IF;
 IF NEW.status='settled' THEN
  IF receipt.status<>'settled' OR NEW.actual_tokens IS NULL OR NEW.actual_tokens<=0
   OR NEW.actual_tokens>receipt.reserved_tokens
   OR to_jsonb(NEW.actual_tokens) IS DISTINCT FROM receipt.raw_response#>'{usageMetadata,totalTokenCount}'
   OR receipt.usage->'provider_usage' IS DISTINCT FROM receipt.raw_response->'usageMetadata' THEN
   RAISE EXCEPTION 'TARGET_MODEL_LINK_USAGE_MISMATCH'; END IF;
 ELSE
  IF NEW.actual_tokens IS NOT NULL
   OR (NEW.status='unknown_hold' AND receipt.status NOT IN ('unknown_hold','rejected'))
   OR (NEW.status<>'unknown_hold' AND NEW.status<>receipt.status) THEN
   RAISE EXCEPTION 'TARGET_MODEL_LINK_UNKNOWN_MUST_REMAIN_NULL'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER target_model_link_fence BEFORE INSERT OR UPDATE OR DELETE
 ON ai_v2.model_call_reservations FOR EACH ROW
 EXECUTE FUNCTION ai_v2.target_model_link_transition();
COMMIT;
