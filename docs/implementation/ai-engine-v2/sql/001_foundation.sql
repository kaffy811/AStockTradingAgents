-- REVIEWABLE DDL ONLY. Not an Alembic revision; never applied at app startup.
-- In production: integrate into the existing release manifest + Alembic gate.
BEGIN;
CREATE SCHEMA ai_v2;
CREATE TABLE ai_v2.data_snapshots (
 snapshot_id uuid PRIMARY KEY,
 entity_id text NOT NULL,
 revision integer NOT NULL CHECK (revision > 0),
 trade_date date,
 source_time timestamptz,
 fetch_time timestamptz NOT NULL,
 available_time timestamptz NOT NULL,
 as_of timestamptz NOT NULL,
 source_digest char(64) NOT NULL CHECK (source_digest ~ '^[a-f0-9]{64}$'),
 admission_ref text NOT NULL,
 trading_status text NOT NULL CHECK (trading_status IN ('preopen','auction','continuous','break','closed','holiday','suspended','unknown')),
 freshness text NOT NULL CHECK (freshness IN ('live_verified','delayed','eod_current','stale','unknown')),
 completeness text NOT NULL CHECK (completeness IN ('complete','partial','unavailable','not_applicable')),
 execution_status text NOT NULL CHECK (execution_status IN ('queued','running','succeeded','failed','cancelled')),
 answer_completeness text NOT NULL CHECK (answer_completeness IN ('answered','partial','needs_clarification','unavailable')),
 model_status text NOT NULL CHECK (model_status IN ('enabled','disabled','quota_limited','provider_error')),
 coverage_valid integer NOT NULL CHECK (coverage_valid >= 0),
 coverage_eligible integer NOT NULL CHECK (coverage_eligible >= coverage_valid),
 degrade_reason jsonb NOT NULL CHECK (jsonb_typeof(degrade_reason)='array'),
 evidence_refs jsonb NOT NULL CHECK (jsonb_typeof(evidence_refs)='array'),
 packet jsonb NOT NULL,
 packet_sha256 char(64) NOT NULL CHECK (packet_sha256 ~ '^[a-f0-9]{64}$'),
 CHECK (fetch_time <= as_of AND available_time <= as_of AND (source_time IS NULL OR source_time <= available_time)),
 CHECK (freshness <> 'live_verified' OR source_time IS NOT NULL),
 CHECK (trade_date IS NULL OR trade_date <= (as_of AT TIME ZONE 'Asia/Shanghai')::date),
 CHECK (jsonb_typeof(packet)='object'),
 CHECK ((packet->>'snapshot_id') IS NOT DISTINCT FROM snapshot_id::text),
 CHECK ((packet->>'entity_id') IS NOT DISTINCT FROM entity_id),
 CHECK ((packet->>'trading_status') IS NOT DISTINCT FROM trading_status),
 CHECK ((packet->>'freshness') IS NOT DISTINCT FROM freshness),
 CHECK ((packet->>'completeness') IS NOT DISTINCT FROM completeness),
 CHECK ((packet->>'execution_status') IS NOT DISTINCT FROM execution_status),
 CHECK ((packet->>'answer_completeness') IS NOT DISTINCT FROM answer_completeness),
 CHECK ((packet->>'model_status') IS NOT DISTINCT FROM model_status),
 UNIQUE(entity_id, revision)
);
-- Publication eligibility is supplied by the existing admitted publication
-- service, not a browser supplied 'verified' flag or a new HMAC by itself.
CREATE TABLE ai_v2.conversation_state (
 conversation_id uuid PRIMARY KEY REFERENCES public.chat_sessions(id) ON DELETE CASCADE,
 owner_id uuid NOT NULL REFERENCES public.app_users(id) ON DELETE CASCADE,
 revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
 active_symbol text,
 active_scope text NOT NULL DEFAULT 'none',
 state jsonb NOT NULL DEFAULT '{}',
 expires_at timestamptz NOT NULL,
 CHECK (active_scope='instrument' OR active_symbol IS NULL)
);
CREATE TABLE ai_v2.turn_requests (
 run_id uuid PRIMARY KEY,
 owner_id uuid NOT NULL REFERENCES public.app_users(id) ON DELETE CASCADE,
 conversation_id uuid NOT NULL REFERENCES public.chat_sessions(id) ON DELETE CASCADE,
 idempotency_key uuid NOT NULL,
 request_hash char(64) NOT NULL CHECK (request_hash ~ '^[a-f0-9]{64}$'),
 execution_status text NOT NULL DEFAULT 'queued' CHECK (execution_status IN ('queued','running','succeeded','failed','cancelled')),
 answer_completeness text NOT NULL DEFAULT 'unavailable' CHECK (answer_completeness IN ('answered','partial','needs_clarification','unavailable')),
 model_status text NOT NULL DEFAULT 'disabled' CHECK (model_status IN ('enabled','disabled','quota_limited','provider_error')),
 request_body jsonb NOT NULL,
 route_plan jsonb,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(owner_id, idempotency_key)
);
CREATE TABLE ai_v2.answer_commits (
 run_id uuid PRIMARY KEY REFERENCES ai_v2.turn_requests(run_id) ON DELETE CASCADE,
 answer_id uuid NOT NULL UNIQUE,
 context_snapshot_id uuid NOT NULL REFERENCES ai_v2.data_snapshots(snapshot_id),
 payload jsonb NOT NULL,
 evidence_payload jsonb NOT NULL,
 evidence_sha256 char(64) NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
 payload_sha256 char(64) NOT NULL CHECK (payload_sha256 ~ '^[a-f0-9]{64}$'),
 committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK ((payload->>'answer_id') IS NOT DISTINCT FROM answer_id::text),
 CHECK ((payload->>'turn_request_id') IS NOT DISTINCT FROM run_id::text)
);
CREATE TABLE ai_v2.outbox (
 run_id uuid NOT NULL REFERENCES ai_v2.turn_requests(run_id) ON DELETE CASCADE,
 seq integer NOT NULL CHECK (seq>0),
 event_type text NOT NULL CHECK (event_type IN ('status','answer_committed','done','failed')),
 payload jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(run_id, seq)
);
CREATE TABLE ai_v2.dispatch_outbox (
 run_id uuid PRIMARY KEY REFERENCES ai_v2.turn_requests(run_id) ON DELETE CASCADE,
 dispatched_at timestamptz,
 claim_token uuid,
 completed_at timestamptz,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Worker identity and call_id are persisted before SDK dispatch; a timeout or
-- process death remains unknown_hold. No lease expiry permits blind resending.
CREATE TABLE ai_v2.model_call_reservations (
 call_id uuid PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES ai_v2.turn_requests(run_id),
 call_number smallint NOT NULL CHECK (call_number BETWEEN 1 AND 2),
 status text NOT NULL CHECK (status IN ('reserved','dispatched','settled','unknown_hold','cancelled_confirmed')),
 input_tokens bigint NOT NULL CHECK (input_tokens>=0),
 output_reserved bigint NOT NULL CHECK (output_reserved>=0),
 actual_tokens bigint CHECK (actual_tokens>=0),
 request_hash char(64) NOT NULL,
 budget_reservation_id uuid NOT NULL,
 UNIQUE(run_id, call_number)
);
-- This is a linkage table, NOT a new budget authority. Its reservation ID must
-- refer to the accepted user/global/channel budget transaction implementation.
CREATE FUNCTION ai_v2.reject_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'IMMUTABLE_V2_RECORD'; END; $$;
CREATE TRIGGER snapshot_no_rewrite BEFORE UPDATE ON ai_v2.data_snapshots FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
CREATE TRIGGER answer_no_rewrite BEFORE UPDATE ON ai_v2.answer_commits FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
-- No destructive DOWN is supplied: preserve answers, audits and reservations.
-- SELECT ... ORDER BY pe_ttm ASC NULLS LAST; never COALESCE(pe_ttm, 0).
COMMIT;
