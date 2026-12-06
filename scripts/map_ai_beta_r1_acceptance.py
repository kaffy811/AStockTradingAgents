"""Map 50 Beta cases to retained application traces; never invent observations."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENDPOINTS = ["POST /api/v2/chat/turns", "GET /api/v2/chat/runs/{run_id}",
             "GET /api/v2/chat/runs/{run_id}/evidence", "GET /api/v2/chat/runs/{run_id}/events"]


def load(path: Path):
    return json.loads(path.read_text())


def map_cases(out: Path) -> dict:
    app = out / "application-frozen"
    catalogue = load(ROOT / "docs/implementation/ai-engine-v2/beta-release-acceptance.v1.json")
    originals = {c["case_id"]: c for c in load(ROOT / "docs/ai-engine-v2/eval/cases.json")}
    results = {c["case_id"]: c for c in load(app / "results.json")}
    candidate = load(app / "candidate.json")["candidate_digest"]
    probes = []
    for line in (out / "original-r40-four.log").read_text().splitlines():
        position = line.find('{"probe": "compound_local_response"')
        if position >= 0:
            probes.append(json.loads(line[position:])["observed"])
    assert len(probes) == 4
    rows = []
    for c in catalogue["cases"]:
        row = {"case_id": c["case_id"], "group": c["group"], "title": c["title"],
               "original_case_id": c["original_case_id"],
               "api": ENDPOINTS, "assertions": c["criteria"],
               "fixture_or_material": "explicit isolated synthetic fixtures",
               "candidate_digest": candidate, "evidence": [],
               "status": "blocked", "execution_method": "not executed against Beta source path",
               "remaining_round": "R3", "reason": "BETA_REAL_SOURCE_MODEL_WIRING_NOT_DELIVERED",
               "real_source_and_gemini_required": c["real_source_and_gemini_required"],
               "production_acceptance": False}
        original = c["original_case_id"]
        if original:
            result = results[original]
            trace = app / result["trace_artifact"]
            assert hashlib.sha256(trace.read_bytes()).hexdigest() == result["trace_sha256"]
            actual = load(trace)
            assert actual["query"] == originals[original]["query"]
            primary = actual["primary"]
            complete = (result["status"] == "passed" and primary["status_http"] == 200
                        and primary["evidence_http"] == 200 and primary["sse_status"] == 200
                        and primary["status"]["result"] is not None
                        and "event: answer_committed" in primary["sse_raw"])
            row.update(query=actual["query"], original_expected=originals[original]["expected"],
                original_p0_assertions=originals[original]["p0_assertions"],
                evidence=[str(trace.relative_to(ROOT))],
                assertions=[*c["criteria"], "JSON/Evidence/SSE=200; committed answer present; original checks preserved"],
                fixture_or_material=actual["fixture_id"], status="passed_fixture_application" if complete else result["status"],
                execution_method="original 120 runner: real ASGI/PG/outbox/replay; synthetic auth/source; model disabled",
                remaining_round="R6_target_auth_and_R7_release_recheck", reason="ISOLATED_APP_ONLY")
        elif c["group"] == "mixed_request":
            observed = probes[int(c["case_id"].rsplit("-", 1)[1]) - 1]
            assert observed["answer_completeness"] != "answered" and observed["model_records"] == 0
            assert observed["evidence_http"] == observed["sse_http"] == 200
            assert observed["sse_answer_committed"] is True
            row.update(query=observed["question"], status="passed_fixture_application",
                evidence=[str((out / "original-r40-four.log").relative_to(ROOT)),
                          str((out / "original-r40-four.xml").relative_to(ROOT))],
                assertions=[*c["criteria"], "answer_completeness!=answered; model_records=0; evidence/SSE=200"],
                execution_method="byte-identical original four probes through ASGI+PG+JSON/SSE",
                remaining_round="same_round_independent_review", reason="TECHNICAL_SELFTEST_NOT_INDEPENDENT_SIGNOFF")
        elif c["case_id"] in {"BETA-DELIVERY-1", "BETA-DELIVERY-2"}:
            key = "E01" if c["case_id"].endswith("1") else "I09"
            trace = load(app / "traces" / (key + ".json"))
            flow = trace["primary"]
            if key == "E01":
                assert flow["replay"]["run_id"] == flow["run_id"]
                assert flow["database"]["answer"] is not None and flow["database"]["model_reservations"] == []
            else:
                assert results[key]["status"] == "passed"
            row.update(status="passed_fixture_application", query=trace["query"],
                evidence=[str((app / "traces" / (key + ".json")).relative_to(ROOT))],
                execution_method="actual ASGI duplicate/changed-key request and PG trace; zero paid calls",
                remaining_round="R3_paid_replay_and_R6_real_auth", reason="DETERMINISTIC_DELIVERY_SUBSET_ONLY")
        elif c["case_id"].startswith("BETA-DATA-"):
            _, _, security, day = c["case_id"].split("-")
            scope = load(out / "scope.v1.json")["equities"][int(security)-1]
            row.update(entity_id=scope["entity_id"], day_index=int(day), query=f'{scope["name"]}：解释这份收盘记录',
                api=["POST /api/v2/beta/close-snapshots (R2 to implement)", *ENDPOINTS],
                fixture_or_material=f"R2 signed capture: {scope['entity_id']} × confirmed close day {day}; R3 actual model receipt",
                evidence=[str((out / "first-close-plan.v1.json").relative_to(ROOT))],
                remaining_round="R2_original_admission_then_R3_Gemini", reason="REAL_CLOSE_AND_MODEL_RECEIPT_MISSING")
        elif c["case_id"].startswith("BETA-PARAPHRASE-"):
            row.update(query="请说明所附收盘记录的含义及限制", fixture_or_material="R2 admitted snapshot + R3 real model batch",
                remaining_round="R3_real_model_content", reason="REAL_SOURCE_MODEL_PARAPHRASE_NOT_RUN")
        elif c["case_id"].startswith("BETA-ADVERSARIAL-"):
            cases = {"1": "source-text injection", "2": "unknown fact placeholder",
                     "3": "unsupported causal claim or return promise", "4": "future evidence / mixed task"}
            row.update(fixture_or_material="R3 application injection: " + cases[c["case_id"].rsplit("-", 1)[1]],
                evidence=["backend/tests/test_ai_engine_v2_gemini_trial.py", "backend/tests/test_ai_engine_v2_request_coverage.py"],
                execution_method="supporting unit/app regressions executed; specific Beta case pending R3",
                reason="RELATED_TESTS_DO_NOT_REPLACE_EXACT_BETA_APPLICATION_INJECTION")
        elif c["case_id"].startswith("BETA-FAULT-"):
            row.update(fixture_or_material="R2/R3 fault-injection source/model transport, no billable calls",
                evidence=["backend/tests/test_ai_engine_v2_gemini_trial.py", "backend/tests/test_ai_engine_v2_source_application.py"],
                remaining_round="R2_source_fault_or_R3_application_model_fault",
                reason="LOWER_OR_TRIAL_PROFILE_REGRESSIONS_ARE_NOT_BETA_PATH_ACCEPTANCE")
        elif c["case_id"] == "BETA-DELIVERY-3":
            row.update(fixture_or_material="two-owner synthetic app; R6 real accounts", remaining_round="R1_product_HTTP_contract_decision_then_R6",
                evidence=[str((app / "traces/I10.json").relative_to(ROOT))],
                execution_method="original I10 executed; 403/404 contract difference retained",
                reason="I10_EXPECTS_403_CURRENT_HIDDEN_RESOURCE_RETURNS_404_NO_SILENT_CHANGE")
        elif c["case_id"] == "BETA-DELIVERY-4":
            row.update(fixture_or_material="R3 in-progress stream disconnection + reconnect; R6 browser/proxy",
                evidence=[str((app / "traces/E01.json").relative_to(ROOT))],
                execution_method="completed-stream Last-Event-ID replay observed only",
                remaining_round="R3_midstream_recovery_then_R6_proxy",
                reason="POST_COMPLETION_CURSOR_TEST_NOT_FULL_MIDSTREAM_FAILURE_ACCEPTANCE")
        elif c["case_id"] == "BETA-CLOSED-SCOPE":
            row.update(api=[*ENDPOINTS, "GET /api/v2/beta/capabilities (R5 to wire)"],
                fixture_or_material="capabilities.v1.json; R5 UI/suggestions/direct-API exclusion matrix",
                evidence=[str((out / "capabilities.v1.json").relative_to(ROOT))], remaining_round="R5_closed_scope_matrix",
                reason="CONTRACT_FROZEN_FRONTEND_AND_EXECUTION_GATES_NOT_YET_WIRED")
        elif c["case_id"] == "BETA-ROLLBACK":
            row.update(fixture_or_material="R6 fixed images/manifest, real proxy and preserved ledger", remaining_round="R6_then_R8",
                reason="TARGET_PROXY_ROLLBACK_NOT_RUN")
        assert row["api"] and row["assertions"] and row["fixture_or_material"] and row["remaining_round"]
        rows.append(row)
    assert len(rows) == 50 and len({r["case_id"] for r in rows}) == 50
    result = {"kind": "ai_beta_r1_application_mapping.v1", "candidate_digest": candidate,
              "scope": "isolated_fixture_application_not_release_acceptance",
              "counts": dict(Counter(r["status"] for r in rows)), "cases": rows,
              "real_source_model_deliveries": 0, "production_release_passed": False}
    (out / "acceptance-mapping-50.v1.json").write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    return {"mapped": 50, "counts": result["counts"], "real_source_model_deliveries": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True)
    print(json.dumps(map_cases(parser.parse_args().artifacts.absolute()), ensure_ascii=False))
