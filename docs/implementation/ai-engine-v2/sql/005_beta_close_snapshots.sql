-- Install only in the separate, private V2 source-acceptance database.
-- The shared provider authority and its counters are NOT copied into this DB.
CREATE TABLE ai_v2.beta_source_captures(
 capture_id uuid PRIMARY KEY,
 task_id uuid NOT NULL,
 owner_id uuid NOT NULL REFERENCES public.app_users(id),
 entity_id text NOT NULL,
 trade_date date NOT NULL,
 profile_sha256 varchar(64) NOT NULL,
 manifest_sha256 varchar(64) NOT NULL,
 bundle_ref varchar(64) NOT NULL,
 admitted_at timestamptz NOT NULL,
 sealed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 UNIQUE(task_id,entity_id), CHECK(sealed_at>=admitted_at)
);
CREATE FUNCTION ai_v2.beta_capture_no_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'BETA_CAPTURE_IMMUTABLE'; END $$;
CREATE TRIGGER beta_capture_immutable BEFORE UPDATE OR DELETE ON ai_v2.beta_source_captures
 FOR EACH ROW EXECUTE FUNCTION ai_v2.beta_capture_no_mutation();
