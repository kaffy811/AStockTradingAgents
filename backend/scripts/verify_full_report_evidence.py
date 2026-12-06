"""Run the fixed G0/G1 corpus in a fresh private-socket PostgreSQL database."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from sqlalchemy import func, select
from sqlalchemy.engine import make_url


async def verify(catalog: dict, pdf_dir: Path, output: Path, bundles_output: Path | None = None) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.models.full_report_evidence import ReportEvidenceBuild, ReportPageArtifact, ReportRevision
    from app.models.report_document import ReportDocument
    from app.models.stock_master import StockMaster
    from app.services.full_report.preparation import prepare_report_evidence, read_page_artifact
    from app.services.full_report import reviews, beta_store
    from app.services.full_report.analysis_evidence import freeze_bundle, PROCESSOR_AT_IMPORT

    from app.services.report_pdf_storage import report_pdf_roots

    root = report_pdf_roots()[0]
    root.mkdir(parents=True, exist_ok=True)
    try:
        async with AsyncSessionLocal.begin() as db:
            if await db.scalar(select(func.count()).select_from(ReportDocument)):
                raise ValueError("USE_FRESH_ISOLATED_DATABASE")
            issuers = {row["ts_code"]: row["company_name"] for row in catalog["samples"]}
            for code, name in issuers.items():
                db.add(StockMaster(market="CN", symbol=code.split(".")[0], name=name, source="g0_official_source_catalog",
                                   exchange={"SH": "SSE", "SZ": "SZSE", "BJ": "BSE"}[code.split(".")[1]]))
            for number, row in enumerate(catalog["samples"], 91000):
                source = pdf_dir / f"{row['sample_id']}.pdf"
                content = source.read_bytes()
                if hashlib.sha256(content).hexdigest() != row["sha256"]:
                    raise ValueError("SOURCE_REVISION_CHANGED")
                original = root / f"{number}.pdf"
                original.write_bytes(content)
                kind = {"semi_annual": "semi"}.get(row["report_type"], row["report_type"])
                end = {"annual": "12-31", "semi": "06-30", "q1": "03-31", "q3": "09-30"}[kind]
                db.add(ReportDocument(
                    id=number, ts_code=row["ts_code"], report_year=row["report_year"], report_type=kind,
                    period_end=f"{row['report_year']}-{end}", disclosure_date=row["disclosure_date"],
                    title=row["title"], pdf_url=row["source_url"], local_path=str(original), file_sha256=row["sha256"],
                ))
        semaphore = asyncio.Semaphore(2)
        pilot_ids = {s['sample_id'] for s in json.loads(Path(beta_store.__file__).with_name('beta_pilot_cases.json').read_text())['samples']}
        bundles: list[dict] = []

        async def prepare(number: int, row: dict) -> dict:
            async with semaphore:
                started = monotonic()
                item = {"sample_id": row["sample_id"], "sha256": row["sha256"], "expected_pages": row["physical_pages"]}
                try:
                    result = await prepare_report_evidence(
                        number, row["ts_code"], as_of=datetime.now(timezone.utc), template=row["template"],
                    )
                    async with AsyncSessionLocal() as db:
                        build = await db.get(ReportEvidenceBuild, result["build_id"])
                        pages = (await db.scalars(select(ReportPageArtifact).where(
                            ReportPageArtifact.build_id == result["build_id"],
                        ).order_by(ReportPageArtifact.physical_page))).all()
                        if len(pages) != row["physical_pages"]:
                            raise ValueError("PAGE_INVENTORY_INCOMPLETE")
                        revision = await db.get(ReportRevision, result["revision_id"])
                        if (revision.sha256 != row["sha256"] or revision.metadata_snapshot["sha256"] != row["sha256"]
                                or hashlib.sha256((root / revision.stored_object_key).read_bytes()).hexdigest() != row["sha256"]):
                            raise ValueError("ORIGINAL_REVISION_INTEGRITY_FAILURE")
                        for page in pages:
                            payload = await asyncio.to_thread(read_page_artifact, page.storage_key, page.payload_sha256)
                            if payload["physical_page"] != page.physical_page:
                                raise ValueError("PAGE_ARTIFACT_MISMATCH")
                        tail = await asyncio.to_thread(read_page_artifact, pages[-1].storage_key, pages[-1].payload_sha256)
                        if tail["physical_page"] != len(pages):
                            raise ValueError("TAIL_PAGE_MISMATCH")
                        item.update(
                            status="prepared", physical_pages=len(pages), native_pages=result["native_pages"],
                            verified_cell_candidates=len(build.manifest["facts"]),
                            gap_count=len(result["gaps"]), conflict_count=len(result["conflicts"]),
                            quality_status=result["quality_status"],
                            key_field_coverage=build.manifest["key_field_coverage"],
                            build_id=result["build_id"], revision_id=result["revision_id"],
                            field_diagnostics=build.manifest["field_diagnostics"],
                            financial_cell_provenance=build.manifest["financial_cell_provenance"],
                            facts=build.manifest["facts"],
                            currency_review_inventory=build.manifest["currency_review_inventory"],
                            page_quality_counts={state: sum(page.quality_status == state for page in pages)
                                                 for state in sorted({page.quality_status for page in pages})},
                            page_quality_gaps=[gap for gap in build.manifest["gaps"] if "physical_page" in gap],
                            gap_codes=sorted({gap["code"] for gap in build.manifest["gaps"]}),
                            original_integrity_checked=True,
                            page_artifacts_checked=len(pages),
                        )
                        if bundles_output is not None and row['sample_id'] in pilot_ids:
                            bundle = await freeze_bundle(db, result['build_id'])
                            context = await reviews._context(db, result['build_id'], lock=False)
                            blockers = beta_store.generation_data_blockers(context, bundle)
                            item['generation_data_blockers'] = blockers
                            item['frozen_source_gaps'] = len(bundle['gaps'])
                            bundles.append({'sample_id': row['sample_id'], 'build_id': result['build_id'],
                                            'data_blockers': blockers, 'bundle': bundle})
                except Exception as exc:
                    item.update(status="rejected", error_code=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
                item["seconds"] = round(monotonic() - started, 2)
                print(json.dumps({k: v for k, v in item.items() if k not in {
                    'field_diagnostics', 'financial_cell_provenance', 'facts', 'currency_review_inventory',
                }}, ensure_ascii=False), flush=True)
                return item

        results = await asyncio.gather(*(prepare(number, row) for number, row in enumerate(catalog["samples"], 91000)))
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x") as target:
            json.dump({"samples": results, "full_analysis_completed": 0, "financial_reviews_approved": 0}, target, ensure_ascii=False, indent=2)
        if bundles_output is not None:
            if {b['sample_id'] for b in bundles} != pilot_ids:
                raise ValueError('ALL_EIGHT_ORIGINAL_BUNDLES_REQUIRED')
            with bundles_output.open('x') as target:
                json.dump({'processor_sha256': PROCESSOR_AT_IMPORT, 'public_official_source_only': True,
                           'new_model_calls': 0, 'entries': sorted(bundles, key=lambda b: b['sample_id'])},
                          target, ensure_ascii=False)
    finally:
        await async_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("backend/tests/fixtures/full_report_sample_plan.json"))
    parser.add_argument("--pdf-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bundles-output", type=Path, help="Export fixed eight public-source frozen bundles for offline planning only.")
    args = parser.parse_args()
    dsn = os.environ.get("FULL_REPORT_TEST_DATABASE_URL")
    if not dsn:
        raise SystemExit("Set FULL_REPORT_TEST_DATABASE_URL to a fresh private-socket PostgreSQL database.")
    url = make_url(dsn)
    socket = url.query.get("host")
    if (
        url.drivername != "postgresql+asyncpg" or url.host is not None or url.password is not None
        or not isinstance(socket, str) or not Path(socket).is_dir() or Path(socket).stat().st_mode & 0o077
    ):
        raise SystemExit("A PostgreSQL Unix socket in an owner-only directory is required.")
    os.environ["DATABASE_URL"] = dsn
    asyncio.run(verify(json.loads(args.catalog.read_text()), args.pdf_dir, args.output, args.bundles_output))


if __name__ == "__main__":
    main()
