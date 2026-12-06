# Local acceptance derivative only. Verify the frozen base ID and uv.lock first.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG DEPLOYMENT_SHA
ARG ACCEPTANCE_ROLE=candidate
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA \
      org.panxiao.acceptance.role=$ACCEPTANCE_ROLE \
      org.panxiao.acceptance.only=true
WORKDIR /app
COPY backend/app/ /app/app/
COPY backend/scripts/ /app/scripts/
COPY backend/alembic/ /app/alembic/
COPY backend/alembic.ini /app/alembic.ini
ENV INDUSTRY_PUBLICATION_READ_V2_ENABLED=false INDUSTRY_COLLECTION_V2_ENABLED=false \
    ENABLE_REPORT_QA=false ENABLE_REPORT_RAG=false ENABLE_REPORT_PDF=false \
    FULL_ANALYSIS_BETA_ENABLED=false FULL_ANALYSIS_USER_ENABLED=false \
    FULL_ANALYSIS_USER_OPEN_ENROLLMENT=false FULL_ANALYSIS_PAID_EXECUTION_ENABLED=false \
    GEMINI_API_KEY="" OPENAI_API_KEY="" DEEPSEEK_API_KEY="" DEEPSEEK_API_KEY_STAGING=""
CMD ["/app/.venv/bin/python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
