-- Reviewed additive acceptance extension in the EXISTING provider authority.
-- Not a production Alembic upgrade or automatic startup action.
-- Account gate persists after expiry: it never reopens legacy dispatch.
CREATE TABLE public.beta_source_extension(
 version text PRIMARY KEY CHECK(version='beta_source_capture.v1')
);
INSERT INTO public.beta_source_extension VALUES('beta_source_capture.v1');

CREATE TABLE public.beta_source_tasks(
 task_id uuid PRIMARY KEY,
 account_ref varchar(64) NOT NULL REFERENCES public.provider_accounts(account_ref),
 policy_id bigint UNIQUE NOT NULL REFERENCES public.provider_budget_policies(id),
 manifest_sha256 varchar(64) NOT NULL,
 profile_sha256 varchar(64) NOT NULL,
 manifest jsonb NOT NULL,
 owner_id uuid NOT NULL,
 valid_from timestamptz NOT NULL,
 valid_until timestamptz NOT NULL,
 max_requests integer NOT NULL CHECK(max_requests=7),
 approval_ref text UNIQUE NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK(valid_until>valid_from AND valid_until-valid_from<=interval '15 minutes')
);
CREATE TABLE public.beta_source_slots(
 request_id uuid PRIMARY KEY,
 task_id uuid NOT NULL REFERENCES public.beta_source_tasks(task_id),
 slot_id text NOT NULL,
 ordinal integer NOT NULL CHECK(ordinal BETWEEN 1 AND 7),
 endpoint text NOT NULL CHECK(endpoint IN ('stock_basic','trade_cal','daily')),
 params_hash varchar(64) NOT NULL,
 phase_manifest_sha256 varchar(64) NOT NULL,
 UNIQUE(task_id,slot_id), UNIQUE(task_id,ordinal)
);
CREATE TABLE public.beta_source_account_gates(
 account_ref varchar(64) NOT NULL REFERENCES public.provider_accounts(account_ref),
 generation bigint NOT NULL CHECK(generation>0),
 task_id uuid UNIQUE NOT NULL REFERENCES public.beta_source_tasks(task_id),
 PRIMARY KEY(account_ref,generation)
);
CREATE TABLE public.beta_source_task_stops(
 task_id uuid PRIMARY KEY REFERENCES public.beta_source_tasks(task_id),
 reason_code text NOT NULL CHECK(reason_code ~ '^[a-z_]{1,64}$'),
 stopped_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE FUNCTION public.beta_source_no_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'BETA_SOURCE_AUDIT_IMMUTABLE'; END $$;
CREATE TRIGGER beta_tasks_immutable BEFORE UPDATE OR DELETE ON public.beta_source_tasks
 FOR EACH ROW EXECUTE FUNCTION public.beta_source_no_mutation();
CREATE TRIGGER beta_slots_immutable BEFORE UPDATE OR DELETE ON public.beta_source_slots
 FOR EACH ROW EXECUTE FUNCTION public.beta_source_no_mutation();
CREATE TRIGGER beta_gates_immutable BEFORE UPDATE OR DELETE ON public.beta_source_account_gates
 FOR EACH ROW EXECUTE FUNCTION public.beta_source_no_mutation();
CREATE TRIGGER beta_stops_immutable BEFORE UPDATE OR DELETE ON public.beta_source_task_stops
 FOR EACH ROW EXECUTE FUNCTION public.beta_source_no_mutation();

CREATE FUNCTION public.beta_source_enforce_slot() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE gate_task uuid; t public.beta_source_tasks%ROWTYPE;
 s public.beta_source_slots%ROWTYPE; p public.provider_budget_policies%ROWTYPE;
 actual_now timestamptz; day_start timestamptz;
BEGIN
 -- Same account lock/order as the existing reservation service; no I/O here.
 PERFORM pg_advisory_xact_lock(hashtextextended('provider:account:'||NEW.account_ref,0));
 SELECT task_id INTO gate_task FROM public.beta_source_account_gates
  WHERE account_ref=NEW.account_ref ORDER BY generation DESC LIMIT 1;
 IF NOT FOUND THEN RETURN NEW; END IF;
 SELECT * INTO STRICT t FROM public.beta_source_tasks WHERE task_id=gate_task;
 SELECT * INTO s FROM public.beta_source_slots WHERE request_id=NEW.id AND task_id=gate_task;
 actual_now:=clock_timestamp();
 IF s.request_id IS NULL OR NEW.slot IS DISTINCT FROM s.slot_id
  OR NEW.endpoint<>s.endpoint OR NEW.params_hash<>s.params_hash
  OR NEW.policy_id<>t.policy_id OR NEW.run_id IS NOT NULL OR NEW.retry_of IS NOT NULL
  OR actual_now<t.valid_from OR actual_now>=t.valid_until
  OR EXISTS(SELECT 1 FROM public.beta_source_task_stops WHERE task_id=gate_task)
 THEN RAISE EXCEPTION 'BETA_SOURCE_SLOT_NOT_AUTHORIZED'; END IF;
 IF EXISTS(SELECT 1 FROM public.beta_source_slots prior
   WHERE prior.task_id=gate_task AND prior.ordinal<s.ordinal AND NOT EXISTS(
    SELECT 1 FROM public.provider_requests r JOIN public.provider_request_outcomes o ON o.request_id=r.id
    WHERE r.id=prior.request_id AND o.status='completed' AND o.category='success' AND o.receipt_ref IS NOT NULL))
 THEN RAISE EXCEPTION 'BETA_SOURCE_PREDECESSOR_UNSETTLED'; END IF;
 SELECT * INTO STRICT p FROM public.provider_budget_policies WHERE id=t.policy_id;
 IF p.account_ref<>NEW.account_ref OR p.manifest_hash<>t.manifest_sha256
  OR actual_now<p.valid_from OR actual_now>=p.valid_until
 THEN RAISE EXCEPTION 'BETA_SOURCE_POLICY_MISMATCH'; END IF;
 -- Count the ORIGINAL ledger, including all older policies and unknown sends.
 day_start:=date_trunc('day',actual_now AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai';
 IF (SELECT count(*) FROM public.provider_requests WHERE account_ref=NEW.account_ref AND reserved_at>=day_start)>=p.daily_limit
  OR (SELECT count(*) FROM public.provider_requests WHERE account_ref=NEW.account_ref AND reserved_at>actual_now-interval '60 seconds')>=p.minute_limit
  OR (SELECT count(*) FROM public.provider_requests WHERE policy_id=t.policy_id)>=t.max_requests
 THEN RAISE EXCEPTION 'BETA_SOURCE_SHARED_BUDGET_EXHAUSTED'; END IF;
 NEW.reserved_at:=actual_now;
 RETURN NEW;
END $$;
CREATE TRIGGER beta_source_finite_dispatch BEFORE INSERT ON public.provider_requests
 FOR EACH ROW EXECUTE FUNCTION public.beta_source_enforce_slot();

-- Idempotent immutable capture records live in the SEPARATE acceptance DB,
-- installed by 005_beta_close_snapshots.sql, not mixed with provider counters.
