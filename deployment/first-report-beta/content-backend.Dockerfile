FROM tradingagents-backend:schema-3ee070051878-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
COPY app/services/full_report/analysis_contracts.py app/services/full_report/analysis_engine.py app/services/full_report/content_readiness.py app/services/full_report/analysis_validation.py /app/app/services/full_report/
