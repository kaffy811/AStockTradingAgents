-- REVIEWABLE ISOLATED DDL ONLY. Not a production Alembic revision or startup DDL.
-- Apply AFTER 001, only on the explicitly isolated review database.
BEGIN;
CREATE TABLE ai_v2.worker_instances (
 worker_id uuid PRIMARY KEY,
 supervisor_id uuid NOT NULL,
 process_id integer NOT NULL CHECK (process_id > 0),
 registered_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE ai_v2.dispatch_outbox
 ADD COLUMN worker_id uuid REFERENCES ai_v2.worker_instances(worker_id),
 ADD COLUMN executor_profile text CHECK (executor_profile IN ('template_quote_v1'));
CREATE TABLE ai_v2.template_recovery_attempts (
 run_id uuid PRIMARY KEY REFERENCES ai_v2.turn_requests(run_id) ON DELETE CASCADE,
 worker_id uuid NOT NULL REFERENCES ai_v2.worker_instances(worker_id),
 supervisor_id uuid NOT NULL,
 previous_token uuid NOT NULL,
 replacement_token uuid NOT NULL CHECK (replacement_token <> previous_token),
 process_id integer NOT NULL CHECK (process_id > 0),
 exit_code integer NOT NULL,
 observed_at timestamptz NOT NULL,
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(run_id, previous_token)
);
CREATE TRIGGER worker_no_rewrite BEFORE UPDATE ON ai_v2.worker_instances
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
CREATE TRIGGER recovery_no_rewrite BEFORE UPDATE ON ai_v2.template_recovery_attempts
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
-- A concurrent model reservation cannot slip between the recovery eligibility
-- SELECT and commit. Reservation writers serialize on the same run lock.
CREATE FUNCTION ai_v2.guard_recovered_template_call() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM run_id FROM ai_v2.turn_requests WHERE run_id=NEW.run_id FOR NO KEY UPDATE;
 IF EXISTS (SELECT 1 FROM ai_v2.template_recovery_attempts WHERE run_id=NEW.run_id) THEN
  RAISE EXCEPTION 'RECOVERED_TEMPLATE_MODEL_CALL_FORBIDDEN';
 END IF;
 RETURN NEW;
END; $$;
CREATE TRIGGER no_model_call_after_template_recovery
 BEFORE INSERT ON ai_v2.model_call_reservations
 FOR EACH ROW EXECUTE FUNCTION ai_v2.guard_recovered_template_call();
-- No destructive DOWN. No registration of this draft in production migrations.
COMMIT;
