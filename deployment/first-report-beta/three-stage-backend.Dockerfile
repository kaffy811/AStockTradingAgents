# Local fixed dependency base. Its uv.lock/pyproject hashes match 217f exactly.
# Expected local image ID sha256:eb8cd5b37e88e2f93fc52ce5b34635275c099de45f4e6b3cc6bb9ce705c76fe2; verify before building.
FROM tradingagents-backend:staging-gemini-b416d091c4a8-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
WORKDIR /app
# Replace application files completely; retain only the verified dependency layer.
RUN rm -rf /app/app /app/alembic /app/scripts
COPY app/ ./app/
COPY alembic/ ./alembic/
COPY alembic.ini ./
COPY scripts/run_full_report_worker.py scripts/run_first_report_release.py scripts/manage_full_analysis_paid_domain.py scripts/refresh_shared_daily.py scripts/refresh_industry_hot_stocks.py scripts/sync_cninfo_announcements.py ./scripts/
