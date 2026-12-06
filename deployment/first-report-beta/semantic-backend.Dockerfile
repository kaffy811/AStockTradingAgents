FROM tradingagents-backend:final-6841fe2a6f31-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
COPY app/services/full_report/analysis_contracts.py app/services/full_report/analysis_engine.py app/services/full_report/analysis_validation.py app/services/full_report/content_readiness.py app/services/full_report/evidence_granularity.py app/services/full_report/cash_audit_semantics.py /app/app/services/full_report/
