from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field

GOOGLE_MAIL_DOMAINS = frozenset({'gmail.com', 'googlemail.com'})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # App
    app_name: str = "TradingAgents Backend"
    app_env: str = "development"
    app_title: str = "TradingAgents API"
    app_version: str = "1.1.0-free-rc1"
    debug: bool = False
    dynamic_english_mode: Literal["off"] = "off"
    deployment_release_id: str = Field(default="", max_length=80, pattern=r"^[a-zA-Z0-9._-]*$")
    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:3002",
        "http://localhost:5173",
        "http://localhost:5174",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:3001",
        "http://127.0.0.1:3002",
        "http://127.0.0.1:5173",
        "http://127.0.0.1:5174",
    ]

    # Google Identity Services (Web OAuth client ID; no client secret needed).
    google_client_id: str = ""

    report_reader_mode: str = "beginner"  # beginner | standard

    # Bound report synthesis independently from per-request SDK timeouts.
    analysis_synthesis_timeout_seconds: float = Field(default=60.0, gt=0, le=300)

    # Google-only authentication limits: atomic Redis counters, fail closed.
    auth_google_nonce_per_minute: int = Field(default=20, gt=0, le=10000)
    auth_google_login_ip_per_minute: int = Field(default=15, gt=0, le=10000)
    auth_google_login_sub_per_minute: int = Field(default=10, gt=0, le=10000)
    auth_google_register_ip_per_hour: int = Field(default=5, gt=0, le=10000)
    auth_refresh_ip_per_minute: int = Field(default=30, gt=0, le=10000)
    auth_refresh_user_per_minute: int = Field(default=20, gt=0, le=10000)

    # LLM
    llm_provider: str = "gemini"
    deepseek_api_key: str | None = None
    deepseek_analysis_max_tokens: int = Field(default=4096, ge=128, le=16384)
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_default_model: str = "deepseek-flash"
    deepseek_pro_model: str = "deepseek-v4-pro"
    deepseek_reasoner_model: str = "deepseek-flash"  # C32: R1-series reasoning model
    deepseek_model: str = "deepseek-flash"
    openai_api_key: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_max_completion_tokens: int = Field(default=8192, ge=128, le=32768)
    report_chat_model_provider: Literal["system", "deepseek", "openai", "gemini"] = "system"
    report_chat_model: str | None = None
    # C32: When True, FinancialAgent uses deepseek-reasoner for streaming responses.
    # The model produces reasoning_content (思维链) which the frontend displays in
    # the collapsible raw-chain drawer.  Set ENABLE_DEEPSEEK_REASONER=false in .env to disable.
    enable_deepseek_reasoner: bool = True

    # Embedding (Phase 2C / 2D.5)
    # Supported values: mock (default, CI-safe) | openai | deepseek
    embedding_provider: str = "mock"
    embedding_model: str | None = None          # override default model per provider
    embedding_batch_size: int = 64              # max texts per embed_texts() API call
    # Batch-level retry for OpenAI provider (Phase 2D.5)
    embedding_batch_retry_count: int = 2        # retries per batch (0 = no retry)
    embedding_batch_retry_backoff_seconds: float = 1.5  # initial backoff; doubles each retry
    embedding_batch_timeout_seconds: float = 30.0       # per-batch HTTP timeout

    # RAG hybrid search weights (Phase 2D)
    # combined = vector_weight*v + keyword_weight*k + source_boost + recency_boost
    # When one score is absent the weights are auto-normalised (see financial_rag_tool.py)
    rag_vector_weight: float = 0.6
    rag_keyword_weight: float = 0.3
    rag_source_boost_weight: float = 0.07       # max additive boost for official sources
    rag_recency_boost_weight: float = 0.03      # max additive boost for very recent docs
    rag_mmr_enabled: bool = True                # Maximal Marginal Relevance diversity
    rag_mmr_lambda: float = 0.7                 # relevance/diversity trade-off (0=diverse,1=relevant)
    rag_mmr_max_per_doc: int = 2               # max chunks per document in MMR output

    # Database
    database_url: str = Field(..., description="postgresql+asyncpg://...")
    redis_url: str | None = "redis://localhost:6379"
    database_connection_mode: str = "transaction_pooler"  # direct | session_pooler | transaction_pooler
    database_transaction_pool_strategy: str = "small_queue_pool"  # small_queue_pool | null_pool
    database_pool_pre_ping: bool = True
    database_pool_size: int = 2
    database_max_overflow: int = 2
    database_direct_pool_size: int = 5
    database_direct_max_overflow: int = 10
    database_pool_recycle_seconds: int = 1800
    database_pool_timeout_seconds: float = 30.0
    database_command_timeout_seconds: float = 45.0
    database_sql_echo: bool = False
    database_sql_hide_parameters: bool = True
    auth_db_lookup_timeout_seconds: float = 10.0
    auth_db_connect_timeout_seconds: float = 10.0
    auth_db_query_timeout_seconds: float = 10.0
    auth_db_cleanup_timeout_seconds: float = 3.0
    auth_user_cache_ttl_seconds: int = 60
    auth_db_timeout_threshold: int = 3
    auth_circuit_open_seconds: float = 20.0

    # Company V2 RAG repository backend（Phase 6T-J1）
    # 合法值：database（默认，PostgreSQL 永久持久化）/ memory（仅隔离测试用，非永久）
    # database 初始化失败时抛结构化错误，禁止静默 fallback 到 memory。
    company_v2_rag_repository_backend: str = "database"
    company_v2_rag_chunk_batch_size: int = 200
    company_v2_rag_db_run_timeout_seconds: float = 60.0
    chat_runtime_mode: str = "legacy"  # legacy | layered_v1 | shadow
    broker_policy_corpus_path: str = ""  # Trusted operator JSON; never a path from a chat message.
    broker_policy_tenant_id: str = "default"
    chat_layered_intents: str = "financial_report,financial_comparison,official_report_pdf,financial_snapshot,quote_query"
    agent_executor_mode: str = "legacy"  # legacy | pi_compatible_shadow | pi_compatible
    pi_agent_max_turns: int = 3
    pi_agent_max_tool_calls: int = 4
    pi_agent_max_parallel_tools: int = 2
    pi_agent_default_deadline_ms: int = 5000
    pi_official_report_tool_timeout_ms: int = 10000
    pi_agent_shadow_enabled: bool = False
    pi_agent_allowed_agents: str = ""
    pi_agent_shadow_diagnostics_path: str = ""
    # ── Phase 6V-P1.7: staging canary proposal — everything defaults OFF ──
    # Formal enablement requires an approved, versioned authorization; these
    # defaults keep the canary fully disabled (proposal only).
    pi_executor_global_kill_switch: bool = False
    pi_canary_environment: str = "staging"          # staging only; production needs its own authorization
    pi_canary_authorization_status: str = "proposed"  # proposed|approved|rejected|revoked|disabled
    pi_canary_allowed_agents: str = ""              # exact agent ids, comma separated, no wildcards
    pi_canary_rollout_percent: float = 0.0
    pi_canary_max_rollout_percent: float = 5.0
    pi_canary_fallback_mode: str = "legacy"
    pi_canary_environment_kill_switch: bool = False
    pi_canary_agent_kill_switch: bool = False
    pi_canary_authorization_expires_at: str = ""
    pi_canary_config_version: int = 1
    pi_canary_stable_bucket_salt: str = "pi_v1"   # stable across config_version changes; ensures monotonic rollout
    pi_canary_approval_reference: str = ""
    # Phase 6V-P1.24: if set, lifespan writes a sanitized runtime snapshot JSON here.
    # Used by containerized staging probe to verify deployed effective config.
    # Must be writable by the application process; defaults to "" (disabled).
    pi_canary_snapshot_path: str = ""
    pi_canary_auto_rollback_enabled: bool = True
    pi_canary_health_window_minutes: int = 30
    pi_canary_min_sample_size: int = 50
    # Phase 6V-P1.31: provider mode (staging_replay | staging_real)
    # staging_replay = use replay data only (no real provider calls)
    # staging_real   = use real provider (requires all P1.31 gates PASS + explicit authorization)
    pi_canary_provider_mode: str = "staging_replay"

    # ── Phase 6V-P1.31: Real Provider Control Plane ────────────────────────────
    # ALL defaults are fail-closed. NEVER change without explicit project owner authorization.

    # Staging-only DeepSeek API key. MUST be separate from DEEPSEEK_API_KEY (production).
    # Gate D: real provider MUST use this key only; MUST NOT fall back to deepseek_api_key.
    deepseek_api_key_staging: str | None = None

    # Master enable flag. Default False (fail-closed).
    # Gate I: real provider activation requires this = True AND kill_switch = False.
    pi_real_provider_enabled: bool = False

    # Kill switch. Default True (fail-closed). Set False only with authorization.
    # Gate I: if True, all real provider calls are blocked regardless of enabled flag.
    pi_real_provider_kill_switch: bool = True

    # Provider identity
    pi_real_provider_name: str = "deepseek"
    pi_real_provider_model: str = "deepseek-v4-flash"

    # Gate F: maximum real provider requests per activation window (hard cap = 100).
    pi_real_provider_max_requests: int = 100

    # Gate G: maximum real provider cost in CNY per activation window.
    pi_real_provider_max_cost_cny: float = 100.0

    # Gate H: maximum concurrent real provider calls (cross-worker via Redis lease).
    pi_real_provider_max_concurrency: int = 2

    # Gate H: per-minute rate limit for real provider (across all workers)
    pi_real_provider_max_rpm: int = 10

    # Gate H: rate limit — maximum real provider calls per minute (cross-worker sliding window).
    pi_real_provider_rate_limit_per_minute: int = 60

    # Gate H: explicit timeout on OpenAI client (seconds). SDK default is 600s — unsafe.
    pi_real_provider_timeout_seconds: float = 30.0

    # Circuit breaker: consecutive failure threshold before OPEN.
    pi_real_provider_circuit_breaker_failure_threshold: int = 5

    # Circuit breaker: seconds before attempting HALF_OPEN recovery.
    pi_real_provider_circuit_breaker_recovery_seconds: float = 60.0

    # Gate E: pricing version identifier. "unverified" = test fixture only.
    pi_real_provider_pricing_version: str = "unverified"

    # Redis budget namespace (all keys prefixed with this).
    pi_real_provider_budget_namespace: str = "pi_provider_staging"

    # Audit trail: enable logging to pi_real_provider_audit table.
    pi_real_provider_audit_enabled: bool = True
    # Set to False in production to skip Base.metadata.create_all at startup.
    # Production deployments should run: uv run alembic upgrade head
    enable_create_all: bool = True

    # Analysis Run Registry（M40-b）
    # 合法值：memory（默认，进程内，重启清空）/ redis（跨进程，支持多 worker）
    # 设置 ANALYSIS_RUN_REGISTRY=redis 并确保 REDIS_URL 可用后生效。
    analysis_run_registry: str = "memory"
    # Redis 模式下 run 键的 TTL（秒）。默认 6 小时。
    analysis_run_ttl_seconds: int = 21600
    # Redis 模式下每个 run 保留的最大事件条数（LTRIM 截断）。
    analysis_run_event_maxlen: int = 200

    # Default Analysis Engine（M42）
    # 合法值：custom_coordinator（默认，稳定路径）/ langgraph（LangGraph 灰度路径）
    # 仅当请求未显式传 engine 字段时生效；显式 engine 始终优先。
    # 设置 DEFAULT_ANALYSIS_ENGINE=langgraph 可将 staging 灰度至 LangGraph。
    # 非法值自动 fallback 至 custom_coordinator，不影响服务启动。
    default_analysis_engine: str = "custom_coordinator"

    # ETL（Phase 2B）
    # True（默认）：ETL 功能可用，industry_rank 从 PostgreSQL industry_rank_snapshot 读取。
    # False：ETL 关闭，industry_rank 立即返回 partial=True（不影响主服务）。
    etl_enabled: bool = True

    # Stock Fundamental Service（Phase 1）
    # Tushare Pro token — 申请地址 tushare.pro，免费注册后获取
    # 生产环境通过 Docker secrets 注入，禁止硬编码
    tushare_token: str | None = None
    tushare_account_ref: str = ""  # Stable approved account scope; not a token hash.
    tushare_shared_daily_enabled: bool = False
    industry_publication_read_v2_enabled: bool = False
    industry_collection_v2_enabled: bool = False
    industry_dataset_key: str = 'sw2021_l1_pilot_eod_v2'
    # AkShare 备用数据源开关（默认关闭）
    # 设置 ENABLE_AKSHARE=true 后 Tushare 失败时自动降级到 AkShare
    enable_akshare: bool = False
    # Phase 6A: Zero-cost data mode
    # DATA_MODE=free: skip Tushare Pro-only APIs, use BaoStock+AkShare
    data_mode: str = "standard"  # "standard" | "free"
    enable_tushare: bool = True   # Set False in free mode to disable Tushare Pro APIs
    enable_baostock: bool = False  # BaoStock primary for free mode
    enable_report_pdf: bool = False  # Report PDF attachment feature
    enable_report_qa: bool = False  # Emergency quarantine: requires a separately approved release.
    enable_report_rag: bool = False  # Phase 6F: PDF→pgvector RAG
    enable_company_v2_debug_api: bool = True
    debug_company_v2: bool = False
    company_v2_raw_preview_chars: int = 2000
    company_v2_provider_timeout_seconds: float = 8.0
    company_v2_provider_timeout_baostock_seconds: float = 20.0
    company_v2_provider_timeout_akshare_seconds: float = 12.0
    company_v2_provider_timeout_http_seconds: float = 8.0
    company_v2_debug_full_timeout_seconds: float = 45.0
    company_v2_debug_module_timeout_seconds: float = 20.0
    company_v2_debug_script_symbol_timeout_seconds: float = 90.0
    # Phase 6G: Report RAG embedding provider (separate from financial_rag embedding_provider)
    # mock (default, CI-safe, 0-cost) | local (sentence-transformers) | disabled
    report_embedding_provider: str = "mock"
    # Model name or local path for sentence-transformers (used when report_embedding_provider=local)
    # Recommended: BAAI/bge-small-zh-v1.5 (384d), intfloat/multilingual-e5-small (384d)
    report_embedding_model: str | None = None
    # Target embedding dimension — must match report_chunks.embedding vector(N)
    # Default 1536 matches current schema. Change requires new migration.
    report_embedding_dim: int = 384
    # Tushare 令牌桶速率限制（积分/分钟）；基础账户 500，付费账户可调高
    tushare_rate_limit_per_min: int = 500
    # Tushare API 调用超时（秒）
    tushare_timeout_seconds: float = 15.0
    # Fundamental Service 缓存版本号（修改数据结构时递增，自动清空旧缓存）
    fs_cache_version: str = "v1"

    # Multi-Agent Orchestrator (Phase 2E-1)
    # 默认关闭。设置 ENABLE_MULTI_AGENT_ORCHESTRATOR=true 后对复杂金融研究问题
    # 启用多 Agent 编排（FundamentalAgent / MarketAgent / NewsAgent / RiskReview / Synthesis）。
    # 简单行情查询仍走原 FinancialAgent 单 Agent 路径。
    # Orchestrator 内部异常时自动 fallback 至原 FinancialAgent。
    enable_multi_agent_orchestrator: bool = False

    # AI Fundamental Analysis Agent (Phase 3)
    # Fundamental analysis follows the system model unless explicitly overridden.
    # ai_enabled: master switch; set to false to always return partial=true
    ai_provider: str = "system"
    ai_enabled: bool = True
    stock_analysis_enabled: bool = False
    stock_analysis_gemini_api_key: str | None = Field(default=None, repr=False)
    stock_analysis_max_completion_tokens: int = Field(default=4096, ge=128, le=8192)
    stock_analysis_max_calls_per_run: int = Field(default=8, ge=1, le=16)
    stock_analysis_global_daily_calls: int = Field(default=100, ge=1, le=10000)
    stock_analysis_user_daily_calls: int = Field(default=20, ge=1, le=1000)
    stock_analysis_global_concurrency: int = Field(default=4, ge=1, le=32)
    stock_analysis_user_concurrency: int = Field(default=2, ge=1, le=8)

    def llm_api_key_for(self, provider: str) -> str | None:
        if provider in {"gemini", "deepseek", "openai"}:
            return getattr(self, f"{provider}_api_key")
        return None

    @property
    def ai_api_key(self) -> str | None:
        return self.llm_api_key_for(self.effective_ai_provider)

    @property
    def effective_ai_provider(self) -> str:
        return self.llm_provider.lower() if self.ai_provider.lower() == "system" else self.ai_provider.lower()

    # Phase 6K: Report Chat Cache
    report_chat_cache_ttl_seconds: int = 1800        # 30 min default
    enable_report_chat_cache: bool = True
    # P1-E: bumped v1→v2 to invalidate stale caches after Phase 6W-R1 analysis fixes
    report_chat_cache_version: str = "v2"

    # Phase 6K: Report Chat Rate Limit
    report_chat_rate_limit_per_minute: int = 10
    report_chat_rate_limit_per_hour: int = 100
    enable_report_chat_rate_limit: bool = True
    report_chat_global_concurrency: int = 12
    report_chat_user_concurrency: int = 2
    report_chat_global_per_hour: int = 400
    # Internal full-document analysis: PostgreSQL reservation and settlement.
    full_analysis_global_daily_tokens: int = Field(default=12_000_000, ge=1, le=100_000_000)
    full_analysis_account_daily_tokens: int = Field(default=4_000_000, ge=1, le=100_000_000)
    full_analysis_run_tokens: int = Field(default=2_000_000, ge=1, le=100_000_000)
    full_analysis_account_daily_calls: int = Field(default=250, ge=1, le=600)
    # Read-only Beta publications. This never starts generation or opens internal jobs.
    full_analysis_beta_enabled: bool = False
    full_analysis_beta_image_digest: str = Field(default="", pattern=r"^(?:sha256:[a-f0-9]{64})?$")
    full_analysis_beta_manifest_sha256: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    # Ordinary users have a separate, default-closed capability, never an admin role.
    full_analysis_user_enabled: bool = False
    full_analysis_user_open_enrollment: bool = False
    full_analysis_user_ids: list[str] = Field(default_factory=list)
    full_analysis_user_build_ids: list[str] = Field(default_factory=list)
    full_analysis_user_run_tokens: int = Field(default=800_000, ge=1, le=2_000_000)
    full_analysis_user_followup_tokens: int = Field(default=150_000, ge=1, le=500_000)
    # A cumulative pilot bucket does not reset at midnight or per user.
    full_analysis_phase_id: str = Field(default="", pattern=r"^(?:[a-z0-9_-]{1,60})?$")
    full_analysis_phase_token_cap: int = Field(default=10_000_000, ge=1, le=10_000_000)
    full_analysis_phase_initial_tokens: int | None = Field(default=None, ge=0, le=10_000_000)
    full_analysis_paid_execution_enabled: bool = False
    full_analysis_paid_domain_id: str = Field(default='', pattern=r'^(?:[a-z0-9_-]{1,60})?$')
    full_analysis_paid_authority_file: str = ''
    full_analysis_unit_output_tokens: int = Field(default=8192, ge=256, le=8192)
    full_analysis_chapter_output_tokens: int = Field(default=8192, ge=256, le=8192)
    full_analysis_support_output_tokens: int = Field(default=8192, ge=256, le=8192)
    full_analysis_synthesis_output_tokens: int = Field(default=8192, ge=256, le=8192)
    full_analysis_followup_output_tokens: int = Field(default=8192, ge=256, le=8192)

    # Phase 6K: Report Chat Session Memory
    report_chat_memory_ttl_seconds: int = 3600       # 1 hour
    report_chat_memory_max_turns: int = 5
    enable_report_chat_memory: bool = True

    # Phase 6T-H: Financial Evidence Fusion Rollout
    company_v2_financial_fusion_enabled: bool = False
    company_v2_financial_fusion_rollout_percent: int = 0
    company_v2_financial_fusion_symbol_allowlist: str = ""
    company_v2_financial_fusion_auto_run: bool = False
    company_v2_financial_fusion_max_fields_per_request: int = 10
    company_v2_financial_fusion_timeout_seconds: int = 60
    company_v2_financial_fusion_cache_ttl_seconds: int = 86400
    company_v2_financial_fusion_cache_version: str = "v1"
    company_v2_financial_fusion_structured_data_version: str = "v1"
    company_v2_financial_fusion_field_definition_registry_version: str = "v1"
    company_v2_financial_fusion_tolerance_version: str = "v1"
    company_v2_financial_fusion_singleflight_ttl_seconds: int = 60
    company_v2_financial_fusion_stage3_authorized: bool = False
    company_v2_financial_fusion_worker_mode: str = "shadow"
    company_v2_financial_fusion_worker_enabled: bool = False
    company_v2_financial_fusion_worker_lease_seconds: int = 60
    company_v2_financial_fusion_worker_heartbeat_seconds: int = 15

    # ── Phase MVP-R1.1: Invite-Only MVP Launch Controls ───────────────────────
    # Wave management
    mvp_max_invited_users: int = 50
    mvp_wave1_max_users: int = 10
    mvp_wave2_max_users: int = 30
    mvp_wave3_max_users: int = 50
    mvp_current_wave: int = 0          # 0=not started, 1=wave1, 2=wave2, 3=wave3

    # Quota
    mvp_daily_quota_per_user: int = 10
    mvp_global_daily_quota: int = 300
    mvp_max_concurrent_per_user: int = 1

    # Access control
    mvp_public_registration_enabled: bool = False   # Deprecated: Google-only admission ignores legacy invite flags
    mvp_new_invites_enabled: bool = True
    mvp_new_login_enabled: bool = True
    mvp_new_chat_enabled: bool = True

    # Kill switches (independent)
    mvp_kill_invites: bool = False
    mvp_kill_login: bool = False
    mvp_kill_chat: bool = False

    # Auth
    secret_key: str = Field(..., min_length=16)
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30

    # Email verification (Phase MVP-R1.3 / MVP-R1.3-sec)
    # Self-service requires an explicit deployment choice; verified users are
    # ordinary accounts. Retain allowlist mode for isolated invitation tests.
    email_login_enabled: bool = False
    email_login_admission_mode: Literal["allowlist", "self_service"] = "allowlist"
    email_login_allowlist: str = ""
    email_login_global_send_hourly_limit: int = Field(default=60, gt=0, le=10000)
    # EMAIL_PROVIDER: fake (legacy default) | resend | sendgrid | smtp
    email_provider: str = "fake"
    email_from: str = "noreply@tradingagents.ai"
    email_api_key: str | None = None
    email_smtp_host: str = ""
    email_smtp_port: int = Field(default=465, gt=0, le=65535)
    email_smtp_username: str = ""
    email_smtp_password: str = ""
    email_verification_ttl_seconds: int = 600   # 10 minutes
    # Legacy password registration is retired; retained for rollback/tools.
    email_verification_required: bool = False
    # HMAC-SHA256 secret for verification code hashing.
    # MUST be set to a random 32+ byte value in staging/production.
    # Empty string → fail-closed at startup when app_env is staging/production.
    email_verification_hmac_secret: str = ""

    # HMAC-SHA256 secret for 8-char invite code hashing (Phase MVP-R1.3-sec).
    # MUST differ from SECRET_KEY and EMAIL_VERIFICATION_HMAC_SECRET.
    # MUST be at least 32 bytes in staging/production.
    # Empty string → fail-closed at startup when app_env is staging/production.
    invite_code_hmac_secret: str = ""

    # IP rate limiting (Phase MVP-R1.3-sec)
    # Comma-separated list of IPv4/IPv6 addresses of trusted reverse proxies.
    # Only these IPs may contribute an X-Forwarded-For header that we trust.
    trusted_proxy_ips: str = "127.0.0.1,::1"
    # Max verification code sends per IP per clock-hour
    email_ip_send_hourly_limit: int = 20
    # Max verification code failures per IP before IP is blocked (TTL: 1 hour)
    email_ip_fail_hourly_limit: int = 15
    # Max registration attempts per IP per clock-hour
    register_ip_hourly_limit: int = 10


settings = Settings()


def get_settings() -> Settings:
    """Return the singleton settings instance."""
    return settings
