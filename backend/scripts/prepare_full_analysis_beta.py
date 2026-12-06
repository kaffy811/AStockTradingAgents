"""Prepare an offline AI review handoff; no DB, model, worker or publication.

The R2 export is a historical baseline, NOT a current result or an attestation.
Only allowlisted source files are copied; secrets and external scripts excluded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

from scripts.verify_full_report_r2_export import verify

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[2]


def prepare(output: Path, baseline: Path) -> dict[str, Any]:
    from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, processor_fingerprint
    from app.services.full_report.beta_contracts import POLICY_VERSION, RUNTIME_CHECKS

    checked = verify(baseline)
    registry = json.loads((ROOT / "backend/app/services/full_report/beta_pilot_cases.json").read_text())
    sources = sorted((ROOT / "backend/app/services/full_report").glob("*.py"))
    sources += [ROOT / path for path in (
        "backend/app/services/full_report/beta_pilot_cases.json", "backend/app/models/full_report_beta.py",
        "backend/app/models/full_report_analysis.py", "backend/app/routers/full_report_beta.py",
        "backend/app/routers/full_report_analysis.py", "backend/app/core/config.py", "backend/app/main.py",
        "backend/alembic/versions/2026_11_12_0003_ai_only_beta.py",
        "backend/tests/test_full_report_beta.py", "backend/scripts/manage_full_analysis_beta.py",
        "backend/scripts/prepare_full_analysis_beta.py", "frontend/src/views/FullReportBetaView.vue",
        "frontend/src/utils/fullReportAssurance.js", "frontend/src/api/fullAnalysis.js",
        "frontend/src/router/index.js", "frontend/src/tests/fullReportBeta.test.js",
        "docs/panxiao-v1.5-ai-only-beta-release-policy.md", "docs/full-report-ai-only-beta-implementation.md",
    )]
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    files = []
    for source in sources:
        raw = source.read_bytes()
        relative = str(source.relative_to(ROOT))
        target = output / "source" / relative
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(raw)
        target.chmod(0o600)
        files.append({"path": "source/" + relative, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
    result = {
        "evaluation_policy_version": POLICY_VERSION, "processor_sha256": PROCESSOR_AT_IMPORT,
        "assurance_mode": "automated_only", "human_review_status": "not_performed",
        "fixed_image": None, "release_manifest": None, "beta_enabled": False,
        "actual_beta_ready_reports": 0, "new_model_calls": 0, "professional_approvals": 0,
        "historical_r2_baseline": {**checked, "not_a_current_analysis_result": True,
            "manifest_sha256": hashlib.sha256((baseline / "manifest.json").read_bytes()).hexdigest()},
        "independent_ai_retest": "pending", "runtime_checks": sorted(RUNTIME_CHECKS),
        "samples": [{**sample, "automated_data_status": "not_verified", "automated_content_status": "not_verified",
                     "runtime_verification_status": "not_verified", "analysis_completion_status": "not_started",
                     "beta_release_eligible": False, "actual_run_id": None} for sample in registry["samples"]],
        "original_issue_ids": [f"I{i:02}" for i in range(1, 9)] + [f"F{i:02}" for i in range(1, 11)],
        "files": files,
        "limits": ["No completed independent AI review", "No current real analysis or followups",
                   "No target login, load, proxy or rollback acceptance", "No automatic human approval"],
    }
    if processor_fingerprint() != PROCESSOR_AT_IMPORT:
        raise ValueError("processor changed while exporting handoff")
    with (output / "manifest.json").open("x") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
    (output / "manifest.json").chmod(0o600)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        data = prepare(args.output, args.baseline)
        print(json.dumps({"processor_sha256": data["processor_sha256"], "samples": len(data["samples"]),
                          "beta_ready": 0, "model_calls": 0}, indent=2))
    except (ValueError, KeyError, OSError) as exc:
        log.error("Offline Beta handoff incomplete type=%s", type(exc).__name__)
        raise SystemExit(1) from None
