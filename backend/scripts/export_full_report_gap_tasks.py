"""Compare immutable G1 corpus runs and export the original missing requirements."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def gap_tasks(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    def index(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
        rows = document["samples"]
        result = {row["sample_id"]: row for row in rows}
        if len(rows) != len(result):
            raise ValueError("DUPLICATE_CORPUS_SAMPLE")
        return result

    old, new = index(baseline), index(candidate)
    if old.keys() != new.keys():
        raise ValueError("FIXED_CORPUS_MEMBERSHIP_CHANGED")
    tasks, regressions = [], []

    def requirements_index(sample: dict[str, Any]) -> dict[str, dict[str, Any]]:
        items = sample["key_field_coverage"]["items"]
        result = {item["field"]: item for item in items}
        if len(items) != len(result) or any(item["status"] == "covered" and not item["fact_ids"] for item in items):
            raise ValueError("INVALID_REQUIREMENT_COVERAGE")
        return result

    for sample, previous in old.items():
        current = new[sample]
        if previous["sha256"] != current["sha256"]:
            raise ValueError("SOURCE_REVISION_CHANGED")
        if previous["status"] != "prepared" or current["status"] != "prepared":
            raise ValueError("CORPUS_PREPARATION_INCOMPLETE")
        previous_requirements = requirements_index(previous)
        requirements = requirements_index(current)
        if previous_requirements.keys() != requirements.keys():
            raise ValueError("REQUIREMENT_SET_CHANGED")
        diagnostics = {row["requirement_id"]: row for row in current["field_diagnostics"]}
        for item in previous["key_field_coverage"]["items"]:
            if item["status"] == "covered":
                if requirements[item["field"]]["status"] != "covered":
                    regressions.append({"sample_id": sample, "requirement_id": item["field"],
                                        "diagnostic": diagnostics[item["field"]]})
                continue
            field = item["field"]
            recovered = requirements[field]["status"] == "covered"
            diagnostic = diagnostics.get(field)
            if not recovered and diagnostic is None:
                raise ValueError("MISSING_FIELD_DIAGNOSTIC")
            if diagnostic and (
                diagnostic["build_id"] != current["build_id"]
                or diagnostic["revision_id"] != current["revision_id"]
                or diagnostic["pdf_sha256"] != current["sha256"]
            ):
                raise ValueError("DIAGNOSTIC_INPUT_MISMATCH")
            tasks.append({
                "sample_id": sample, "requirement_id": field, "pdf_sha256": current["sha256"],
                "build_id": current["build_id"], "revision_id": current["revision_id"],
                "engineering_status": "coverage_restored" if recovered else "open",
                "financial_review_status": "pending", "processing_owner": None,
                "resolution_fact_ids": requirements[field]["fact_ids"] if recovered else [],
                "diagnostic": diagnostic,
            })
    return {
        "tasks": tasks, "original_missing_requirements": len(tasks),
        "engineering_coverage_restored": sum(row["engineering_status"] == "coverage_restored" for row in tasks),
        "financial_reviews_approved": 0, "full_analysis_completed": 0,
        "new_missing_requirements": regressions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        baseline_bytes, candidate_bytes = args.baseline.read_bytes(), args.candidate.read_bytes()
        result = gap_tasks(json.loads(baseline_bytes), json.loads(candidate_bytes))
        result.update(baseline_sha256=hashlib.sha256(baseline_bytes).hexdigest(),
                      candidate_sha256=hashlib.sha256(candidate_bytes).hexdigest())
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(result, output, ensure_ascii=False, indent=2)
        log.info("Exported %s original gaps; restored coverage %s; financial review pending",
                 result["original_missing_requirements"], result["engineering_coverage_restored"])
    except (OSError, ValueError, KeyError, TypeError):
        log.exception("G1 gap export failed; no completion approval produced")
        raise SystemExit(1) from None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    main()
