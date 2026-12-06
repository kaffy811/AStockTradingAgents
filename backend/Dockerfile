# ── TradingAgents Backend — Production Dockerfile ──────────────────────────
# python:3.12-slim keeps the image small (~130 MB base) while meeting
# the requires-python = ">=3.12" constraint in pyproject.toml.
# uv is installed as a single self-contained binary so we don't need
# a separate build stage just for the package manager.

FROM python:3.12-slim

ARG DEPLOYMENT_SHA=unknown
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA

# Install uv (pinned version for reproducibility)
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /usr/local/bin/uv

# System deps needed by some transitive packages (e.g. asyncpg, cryptography)
# Keep this minimal — only what compile wheels need.
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Set working directory to the project root inside the container.
# uvicorn is invoked as "uvicorn app.main:app", so the parent of app/ must be CWD.
WORKDIR /app

# ── Dependency installation ──────────────────────────────────────────────────
# Copy only the lock files first so Docker layer cache is reused on code-only
# changes (i.e. the expensive uv sync step is skipped if lock files unchanged).
COPY pyproject.toml uv.lock ./

# --frozen: respect uv.lock exactly (no implicit updates)
# --no-cache: keep image lean; CI/CD layer caching is done at the Docker level
RUN uv sync --frozen --no-cache

# ── Pre-download embedding model ─────────────────────────────────────────────
# Bake the sentence-transformers model into the image so containers start
# without network access and with zero cold-start download latency.
# Model: intfloat/multilingual-e5-small — native 384-dim, matches vector(384) schema.
# Note: BAAI/bge-small-zh-v1.5 outputs 512-dim and is incompatible with the 384-dim schema.
ENV HF_HOME=/app/.cache/huggingface
RUN uv run python -c \
    "from sentence_transformers import SentenceTransformer; \
     m = SentenceTransformer('intfloat/multilingual-e5-small'); \
     dim = m.get_embedding_dimension(); \
     assert dim == 384, f'dim={dim} != 384'; \
     print(f'MODEL_PRELOADED intfloat/multilingual-e5-small dim={dim} OK')"

# ── Application code ─────────────────────────────────────────────────────────
COPY app/ ./app/
COPY scripts/refresh_shared_daily.py scripts/refresh_industry_hot_stocks.py scripts/sync_cninfo_announcements.py scripts/collect_industry_v2.py scripts/provider_budget_admin.py scripts/industry_acceptance_preflight.py scripts/launch_industry_compat.py ./scripts/

# Alembic migration files — needed by the one-shot `migrate` service as well as
# any manual `docker compose exec backend uv run alembic ...` commands.
COPY alembic/ ./alembic/
COPY alembic.ini ./

# Expose the uvicorn port
EXPOSE 8000

# Production startup — no --reload, single worker (asyncio is single-threaded
# so multiple workers would each hold their own event loop; scale horizontally
# by running more replicas instead of intra-process workers).
CMD ["uv", "run", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "1"]
