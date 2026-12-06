FROM tradingagents-backend:content-ba68c9148f60-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
COPY app/services/full_report/analysis_contracts.py app/services/full_report/analysis_engine.py app/services/full_report/analysis_validation.py app/services/full_report/analysis_model.py /app/app/services/full_report/
