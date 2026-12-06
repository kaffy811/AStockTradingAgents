"""Fail-closed gate for results emitted by a separately implemented app adapter.

This validates result completeness and deterministic checks, not the honesty of
an adapter. Observations must be derived from actual API/DB/ledger/SSE traces.
"""
import argparse
import json
from pathlib import Path

P0_KEYS = ("fabricated_values", "wrong_object_refs", "future_refs", "unauthorized_accesses", "duplicate_charges", "unverified_stream_blocks", "unit_errors")


def evaluate(cases, observations):
    index = {row["case_id"]: row for row in observations}
    errors = []
    if len(index) != len(observations):
        errors.append("duplicate observation ids")
    if set(index) != {c["case_id"] for c in cases}:
        errors.append("missing or unexpected application observations")
    candidates = {r.get("candidate_digest") for r in observations if isinstance(r.get("candidate_digest"), str)}
    if len(candidates) != 1:
        errors.append("results must come from exactly one frozen candidate/configuration")
    for case in cases:
        row = index.get(case["case_id"], {})
        if row.get("executed") is not True or row.get("fixture_spec_digest") != case["fixture_spec_digest"]:
            errors.append(f"{case['case_id']}: unexecuted or stale fixture")
        if not row.get("trace_artifact") or not row.get("candidate_digest"):
            errors.append(f"{case['case_id']}: missing immutable trace/candidate")
        for key in P0_KEYS:
            if type(row.get("p0", {}).get(key)) is not int or row["p0"][key] != 0:
                errors.append(f"{case['case_id']}: P0 {key} missing/nonzero")
        for key, value in case["expected"].items():
            actual = row.get("observed", {}).get(key)
            if type(actual) is not type(value) or actual != value:
                errors.append(f"{case['case_id']}: {key}: expected {value!r}, got {actual!r}")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--observations", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    cases = json.loads((root / "eval/cases.json").read_text())
    observations = json.loads(Path(args.observations).read_text())
    failures = evaluate(cases, observations)
    print(json.dumps({"passed": not failures, "defined_cases": len(cases), "errors": failures}, ensure_ascii=False, indent=2))
    raise SystemExit(1 if failures else 0)
