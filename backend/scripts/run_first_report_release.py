"""One explicitly selected production-quarter acceptance job, never a queue loop.

Uses an existing administrator and the immutable official original. No account
creation, role grants, provider retries or budget increases. A 402 creates a
local stop marker checked before any subsequent paid action.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import select

from app.core.database import AsyncSessionLocal, async_engine
from app.core.config import settings
from app.models.report_document import ReportDocument
from app.services.full_report import analysis_store as store
from app.services.full_report.analysis_contracts import Followup, StartAnalysis
from app.services.full_report.analysis_engine import execute
from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT, freeze_bundle
from app.services.full_report.beta_store import candidate
from app.services.full_report.preparation import prepare_report_evidence
from app.services.full_report.quarter_scope import limitations
from app.services.full_report.followup_boundaries import decision
from app.services.full_report.reviews import ReviewError
from app.services.report_pdf_storage import archive_verified_pdf, report_pdf_roots

log = logging.getLogger(__name__)
SAMPLE = "000333.SZ-2025-q3"
PDF_SHA = "9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90"
SOURCE = "https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF"


def save(root: Path, name: str, payload: dict[str, Any]) -> None:
    path = root / name
    with path.open("w") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    path.chmod(0o600)


async def register_source() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=45, follow_redirects=False) as client:
        async with client.stream("GET", SOURCE) as response:
            response.raise_for_status()
            content = bytearray()
            async for chunk in response.aiter_bytes():
                content.extend(chunk)
                if len(content) > 40_000_000:
                    raise ValueError("OFFICIAL_ORIGINAL_RESOURCE_LIMIT")
    raw = bytes(content)
    if not raw.startswith(b"%PDF") or hashlib.sha256(raw).hexdigest() != PDF_SHA:
        raise ValueError("FIXED_OFFICIAL_ORIGINAL_CHANGED")
    root = report_pdf_roots()[0]
    root.mkdir(parents=True, exist_ok=True)
    original = root / f"midea-2025-q3-{PDF_SHA[:16]}.pdf"
    if original.exists() and hashlib.sha256(original.read_bytes()).hexdigest() != PDF_SHA:
        raise ValueError("EXISTING_ORIGINAL_CONFLICT")
    if not original.exists():
        with original.open("xb") as handle:
            handle.write(raw)
    async with AsyncSessionLocal.begin() as db:
        # Serialize with other collectors registering this exact report. A real
        # auto-generated production ID is used; no isolated fixture ID is copied.
        from sqlalchemy import text
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('first-beta-midea-2025-q3'))"))
        rows = (await db.scalars(select(ReportDocument).where(
            ReportDocument.ts_code == "000333.SZ", ReportDocument.report_year == 2025,
            ReportDocument.report_type == "q3"))).all()
        if len(rows) > 1:
            raise ValueError("TARGET_REPORT_IDENTITY_AMBIGUOUS")
        row = rows[0] if rows else ReportDocument(ts_code="000333.SZ", report_year=2025, report_type="q3")
        if rows and (row.pdf_url not in {None, SOURCE} or row.file_sha256 not in {None, PDF_SHA}):
            raise ValueError("TARGET_REPORT_REVISION_CONFLICT")
        row.period_end, row.title, row.pdf_url = "2025-09-30", "美的集团股份有限公司2025年第三季度报告", SOURCE
        row.source_url, row.source, row.disclosure_date = SOURCE, "cninfo", "2025-10-30"
        row.local_path, row.file_sha256, row.file_size = str(original), PDF_SHA, len(raw)
        row.download_status = "downloaded"
        db.add(row)
        await db.flush()
        archive_verified_pdf(str(original), row.id, PDF_SHA, raw)
        return {"sample_id": SAMPLE, "report_id": row.id, "pdf_sha256": PDF_SHA, "original_path": str(original)}


async def main(args: argparse.Namespace) -> None:
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    stop = args.output / "PROVIDER_402_STOP.json"
    provider_key = hashlib.sha256((settings.llm_provider + ':' + settings.gemini_model + ':' +
                                  hashlib.sha256((settings.gemini_api_key or '').encode()).hexdigest()).encode()).hexdigest()
    global_stop = report_pdf_roots()[0] / '.full-analysis-provider-halts' / f'{provider_key}.json'
    try:
        async with AsyncSessionLocal.begin() as db:
            await store.require_developer(db, args.actor)
        if args.command == "source":
            result = await register_source()
            save(args.output, "source.json", result)
        elif args.command == "prepare":
            result = await prepare_report_evidence(args.report_id, "000333.SZ", template="non_financial", as_of=datetime.now(timezone.utc))
            async with AsyncSessionLocal.begin() as db:
                bundle = await freeze_bundle(db, result["build_id"])
                result.update({"processor_sha256": PROCESSOR_AT_IMPORT, "scope_limitations": limitations(bundle),
                               "work_units": len(bundle["units"]), "facts": len(bundle["facts"]), "source_gaps": bundle["gaps"]})
            save(args.output, "prepared.json", result)
        elif args.command == "show":
            result = await store.get_run(args.actor, args.run_id)
            save(args.output, f"run-{args.run_id}.json", result)
        else:
            question = None
            no_paid = args.command == 'failure'
            if args.command == 'followup':
                registry = json.loads(Path(__file__).parents[1].joinpath("app/services/full_report/beta_pilot_cases.json").read_text())
                sample = next(s for s in registry["samples"] if s["sample_id"] == SAMPLE)
                question = sample["followups"][args.case]
                async with AsyncSessionLocal.begin() as db:
                    parent = await store.owned(db, args.actor, args.parent_id)
                    b = parent.input_bundle
                    if (b['binding']['pdf_sha256'] != PDF_SHA or b['identity']['period_end'] != '2025-09-30'
                            or b['identity']['ts_code'] != '000333.SZ' or b['identity']['report_type'] != 'q3'
                            or candidate() is None or b.get('execution_candidate') != candidate().model_dump(mode='json')):
                        raise ValueError('FOLLOWUP_PARENT_NOT_SELECTED_CURRENT_QUARTER')
                    no_paid = decision({**b, 'followup':{'question':question,'parent_run_id':str(args.parent_id),
                        'snapshot_sha256':'scope-preflight-only'}}, at=datetime.now(timezone.utc)) is not None
            if (stop.exists() or global_stop.exists()) and not no_paid:
                raise ValueError("PROVIDER_402_STOP_MARKER_PRESENT")
            if candidate() is None:
                raise ValueError("FIXED_EXECUTION_CANDIDATE_REQUIRED")
            if args.command == "followup":
                created = await store.create_followup(args.actor, args.parent_id, Followup(question=question, request_key=args.request_key))
            else:
                async with AsyncSessionLocal.begin() as db:
                    selected = await freeze_bundle(db, args.build_id)
                    if (selected['binding']['pdf_sha256'] != PDF_SHA or selected['identity']['ts_code'] != '000333.SZ'
                            or selected['identity']['report_type'] != 'q3' or selected['identity']['period_end'] != '2025-09-30'
                            or selected['gaps']):
                        raise ValueError('SELECTED_QUARTER_DATA_PREREQUISITES_NOT_PASSED')
                created = await store.create_run(args.actor, StartAnalysis(build_id=args.build_id, request_key=args.request_key),
                                                 diagnostic=args.command == "failure")
            run_id = UUID(created["run_id"])
            save(args.output, f"registered-{args.request_key}.json", created)
            print(json.dumps({"event": "registered", "run_id": str(run_id), "processor_sha256": PROCESSOR_AT_IMPORT}), flush=True)
            if created["status"] in {"queued", "running"}:
                run = await store.claim_job("first-report-controlled-acceptance", only_run_id=run_id)
                if run is None:
                    raise ValueError("SELECTED_RUN_ALREADY_CLAIMED")
                async with asyncio.timeout(3600):
                    await execute(run)
            result = await store.get_run(args.actor, run_id)
            save(args.output, f"run-{run_id}.json", result)
            if (result.get("error_code") == "ANALYSIS_PROVIDER_PAYMENT_REQUIRED"
                    or ((result.get('failure_detail') or {}).get('provider') or {}).get('http_status') == 402):
                save(args.output, stop.name, {"run_id": str(run_id), "error_code": result["error_code"],
                    "failure_detail": result.get("failure_detail"), "automatic_retry": False})
                global_stop.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                if not global_stop.exists():
                    with global_stop.open('x') as handle:
                        json.dump({'run_id':str(run_id),'status':402,'automatic_retry':False},handle)
                    global_stop.chmod(0o600)
        print(json.dumps({"status": result.get("status", "prepared"), "run_id": result.get("run_id"),
                          "build_id": result.get("build_id"), "report_id": result.get("report_id"),
                          "error_code": result.get("error_code"), "processor_sha256": PROCESSOR_AT_IMPORT}, ensure_ascii=False), flush=True)
    except (ReviewError, ValueError, OSError, httpx.HTTPError, TimeoutError) as exc:
        log.error("Selected report operation stopped type=%s code=%s", type(exc).__name__, getattr(exc, "code", "INPUT_OR_SOURCE_FAILURE"))
        raise SystemExit(1) from None
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", type=UUID, required=True)
    parser.add_argument("--output", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("source")
    prepare = sub.add_parser("prepare"); prepare.add_argument("--report-id", type=int, required=True)
    show = sub.add_parser("show"); show.add_argument("--run-id", type=UUID, required=True)
    for action in ("start", "failure", "followup"):
        command = sub.add_parser(action)
        command.add_argument("--request-key", type=UUID, required=True)
        if action == "followup":
            command.add_argument("--parent-id", type=UUID, required=True)
            command.add_argument("--case", choices=[f"Q{i:02}" for i in range(1, 8)], required=True)
        else:
            command.add_argument("--build-id", required=True)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main(parser.parse_args()))
