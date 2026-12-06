FROM tradingagents-backend:full-7dcce52fc1fa-amd64
ARG DEPLOYMENT_SHA
LABEL org.opencontainers.image.revision=$DEPLOYMENT_SHA
COPY app/llm/gemini_client.py /app/app/llm/gemini_client.py
COPY app/services/full_report/analysis_contracts.py app/services/full_report/analysis_engine.py app/services/full_report/analysis_evidence.py app/services/full_report/analysis_model.py app/services/full_report/analysis_validation.py app/services/full_report/formulas.py /app/app/services/full_report/
