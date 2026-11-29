"""Compatibility mode: j4 budget boundary with v1 reads and model/report gates shut."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import settings
from app.services.provider_request_budget import SCHEMA


def validate_closed_mode() -> dict:
    flags = (
        "industry_publication_read_v2_enabled",
        "industry_collection_v2_enabled",
        "enable_report_qa",
        "enable_report_rag",
        "enable_report_pdf",
        "full_analysis_beta_enabled",
        "full_analysis_user_enabled",
        "full_analysis_user_open_enrollment",
        "full_analysis_paid_execution_enabled",
    )
    if any(getattr(settings, k, True) is not False for k in flags):
        raise ValueError("COMPAT_REQUIRES_CLOSED_FEATURES")
    if any(
        getattr(settings, k, None)
        for k in (
            "gemini_api_key",
            "openai_api_key",
            "deepseek_api_key",
            "deepseek_api_key_staging",
        )
    ):
        raise ValueError("COMPAT_REQUIRES_EMPTY_MODEL_KEYS")
    required = (
        "collect_industry_v2.py",
        "provider_budget_admin.py",
        "industry_acceptance_preflight.py",
    )
    if any(not (Path(__file__).parent / name).is_file() for name in required):
        raise ValueError("COMPAT_RUNTIME_COMMANDS_MISSING")
    return {
        "mode": "j4_budget_v1_read",
        "schema_supported": SCHEMA,
        "features_closed": True,
        "source_calls": 0,
        "model_calls": 0,
        "code_rollback_proven": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    proof = validate_closed_mode()
    if args.check_only:
        print(json.dumps(proof))
        return
    # Fixed process command; no user text, shell fragments or dynamic module name.
    os.execv(
        sys.executable,
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--workers",
            "1",
        ],
    )


if __name__ == "__main__":
    main()
