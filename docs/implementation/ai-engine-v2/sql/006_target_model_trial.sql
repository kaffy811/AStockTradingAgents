-- Explicit isolated-target installation AFTER 003. Never a startup migration.
-- Apply as the trusted target DB installer. Runtime must not own these objects.
BEGIN;
CREATE TABLE ai_v2.target_model_domain(
 singleton boolean PRIMARY KEY CHECK(singleton),
 deployment_id uuid NOT NULL UNIQUE,
 policy_id uuid NOT NULL UNIQUE REFERENCES ai_v2.trial_policies(id),
 policy_sha256 char(64) NOT NULL,
 binding_sha256 char(64) NOT NULL
);
CREATE TRIGGER target_domain_no_update BEFORE UPDATE OR DELETE ON ai_v2.target_model_domain
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
CREATE FUNCTION ai_v2.target_trial_identity()
 RETURNS TABLE(cluster_identifier text,database_name text,database_oid oid)
 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT c.system_identifier::text,current_database(),d.oid
 FROM pg_catalog.pg_control_system() c, pg_catalog.pg_database d
 WHERE d.datname=current_database()
$$;
REVOKE ALL ON FUNCTION ai_v2.target_trial_identity() FROM PUBLIC;
CREATE FUNCTION ai_v2.target_usage_monotonic() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.policy_id<>OLD.policy_id OR NEW.bucket<>OLD.bucket OR NEW.calls<OLD.calls
 OR NEW.tokens<OLD.tokens OR NEW.cost_fen<OLD.cost_fen THEN
 RAISE EXCEPTION 'TARGET_BUDGET_COUNTER_CANNOT_DECREASE'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER target_usage_no_refund BEFORE UPDATE ON ai_v2.trial_usage
 FOR EACH ROW EXECUTE FUNCTION ai_v2.target_usage_monotonic();
CREATE TRIGGER target_usage_no_delete BEFORE DELETE ON ai_v2.trial_usage
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
CREATE TRIGGER target_calls_no_delete BEFORE DELETE ON ai_v2.trial_calls
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
CREATE TRIGGER target_policy_no_delete BEFORE DELETE ON ai_v2.trial_policies
 FOR EACH ROW EXECUTE FUNCTION ai_v2.reject_update();
COMMIT;
