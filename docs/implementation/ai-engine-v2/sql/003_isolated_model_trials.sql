-- ISOLATED ACCEPTANCE ONLY. No startup execution or production migration.
-- This authority covers this approved V2 trial batch, not existing channels.
BEGIN;
CREATE TABLE ai_v2.trial_policies (
 id uuid PRIMARY KEY,
 owner_id uuid NOT NULL REFERENCES public.app_users(id),
 policy jsonb NOT NULL,
 policy_sha256 char(64) NOT NULL,
 halted boolean NOT NULL DEFAULT false,
 halt_reason text,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX trial_one_approval ON ai_v2.trial_policies((policy->>'approval_ref'));
CREATE TABLE ai_v2.trial_usage (
 policy_id uuid NOT NULL REFERENCES ai_v2.trial_policies(id),
 bucket text NOT NULL CHECK (bucket IN ('batch','account','global')),
 calls integer NOT NULL DEFAULT 0 CHECK(calls BETWEEN 0 AND 5),
 tokens bigint NOT NULL DEFAULT 0 CHECK(tokens BETWEEN 0 AND 100000),
 cost_fen bigint NOT NULL DEFAULT 0 CHECK(cost_fen BETWEEN 0 AND 1000),
 PRIMARY KEY(policy_id,bucket)
);
CREATE TABLE ai_v2.trial_calls (
 call_id uuid PRIMARY KEY,
 policy_id uuid NOT NULL REFERENCES ai_v2.trial_policies(id),
 run_id uuid NOT NULL UNIQUE REFERENCES ai_v2.turn_requests(run_id),
 owner_id uuid NOT NULL REFERENCES public.app_users(id),
 request_sha256 char(64) NOT NULL,
 wire_request jsonb NOT NULL,
 reserved_tokens integer NOT NULL CHECK(reserved_tokens=20000),
 reserved_fen integer NOT NULL CHECK(reserved_fen=200),
 output_limit integer NOT NULL CHECK(output_limit BETWEEN 256 AND 2048),
 status text NOT NULL CHECK(status IN ('reserved','counting','dispatched','settled','unknown_hold','rejected')),
 counted_input integer,
 raw_response jsonb,
 raw_sha256 char(64),
 usage jsonb,
 error_code text,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 dispatched_at timestamptz,
 settled_at timestamptz
);
CREATE FUNCTION ai_v2.trial_immutable_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.policy IS DISTINCT FROM OLD.policy OR NEW.owner_id IS DISTINCT FROM OLD.owner_id
 OR NEW.policy_sha256 IS DISTINCT FROM OLD.policy_sha256 OR NEW.id IS DISTINCT FROM OLD.id
 OR (OLD.halted AND NOT NEW.halted) THEN RAISE EXCEPTION 'IMMUTABLE_TRIAL_POLICY'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER trial_policy_no_rewrite BEFORE UPDATE ON ai_v2.trial_policies
 FOR EACH ROW EXECUTE FUNCTION ai_v2.trial_immutable_policy();
CREATE FUNCTION ai_v2.trial_call_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.status IN ('settled','unknown_hold','rejected') THEN RAISE EXCEPTION 'TERMINAL_TRIAL_CALL'; END IF;
 IF NEW.call_id<>OLD.call_id OR NEW.policy_id<>OLD.policy_id OR NEW.run_id<>OLD.run_id
 OR NEW.owner_id<>OLD.owner_id OR NEW.request_sha256<>OLD.request_sha256
 OR NEW.wire_request IS DISTINCT FROM OLD.wire_request OR NEW.reserved_tokens<>OLD.reserved_tokens
 OR NEW.reserved_fen<>OLD.reserved_fen OR NEW.output_limit<>OLD.output_limit THEN
 RAISE EXCEPTION 'IMMUTABLE_TRIAL_INPUT'; END IF;
 IF NOT ((OLD.status='reserved' AND NEW.status IN ('counting','unknown_hold','rejected'))
 OR (OLD.status='counting' AND NEW.status IN ('dispatched','unknown_hold','rejected'))
 OR (OLD.status='dispatched' AND NEW.status IN ('settled','unknown_hold'))) THEN
 RAISE EXCEPTION 'INVALID_TRIAL_TRANSITION'; END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER trial_call_fence BEFORE UPDATE ON ai_v2.trial_calls
 FOR EACH ROW EXECUTE FUNCTION ai_v2.trial_call_transition();
COMMIT;
