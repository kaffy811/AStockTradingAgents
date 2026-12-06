"""Prepare frozen official samples and optionally run real internal model jobs.

Only an owner-only local Unix-socket PostgreSQL test database is accepted.
The generated administrator is synthetic and is never a real account grant.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.engine import make_url

TEST_ACTOR = UUID("a4ce19d1-ff30-43dc-8b74-6765dd583ff1")


async def verify(args: argparse.Namespace) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.models.full_report_evidence import ReportEvidenceBuild
    from app.models.report_document import ReportDocument
    from app.models.stock_master import StockMaster
    from app.models.user import User
    from app.services.full_report.analysis_contracts import StartAnalysis
    from app.services.full_report.analysis_engine import execute
    from app.services.full_report.analysis_store import claim_job, create_run, get_run
    from app.services.full_report.preparation import prepare_report_evidence
    from app.services.report_pdf_storage import report_pdf_roots

    catalog = json.loads(args.catalog.read_text())
    samples = catalog["samples"]
    if args.sample:
        samples = [s for s in samples if s["sample_id"] in args.sample]
        if len(samples) != len(set(args.sample)):
            raise ValueError("SAMPLE_NOT_IN_FROZEN_CATALOG")
    root = report_pdf_roots()[0]
    root.mkdir(parents=True, exist_ok=True)
    try:
        async with AsyncSessionLocal.begin() as db:
            existing_users = (await db.scalars(select(User))).all()
            if any(u.id != TEST_ACTOR or u.username != 'full-analysis-isolated' or u.email != 'full-analysis@test.invalid'
                   for u in existing_users):
                raise ValueError('ISOLATED_SYNTHETIC_ACCOUNT_DATABASE_REQUIRED')
            registered = (await db.scalars(select(ReportDocument.id))).all()
            allowed_ids = set(range(92000, 92000 + len(catalog['samples'])))
            if set(registered) - allowed_ids:
                raise ValueError('ISOLATED_PILOT_DOCUMENT_DATABASE_REQUIRED')
            if await db.get(User, TEST_ACTOR) is None:
                db.add(User(id=TEST_ACTOR, username="full-analysis-isolated", email="full-analysis@test.invalid",
                            hashed_password="no-real-login", is_active=True, is_admin=True))
            for item in samples:
                number = 92000 + next(i for i, s in enumerate(catalog["samples"]) if s["sample_id"] == item["sample_id"])
                if await db.get(ReportDocument, number):
                    continue
                content = (args.pdf_dir / f"{item['sample_id']}.pdf").read_bytes()
                if hashlib.sha256(content).hexdigest() != item["sha256"]:
                    raise ValueError("FROZEN_ORIGINAL_CHANGED")
                original = root / f"{number}.pdf"
                original.write_bytes(content)
                existing = await db.scalar(select(StockMaster).where(StockMaster.market == "CN",
                                                 StockMaster.symbol == item["ts_code"].split(".")[0]))
                if existing is None:
                    db.add(StockMaster(market="CN", symbol=item["ts_code"].split(".")[0], name=item["company_name"],
                                       source="frozen_official_corpus", exchange="SSE" if item["ts_code"].endswith("SH") else "SZSE"))
                    await db.flush()
                kind = {"semi_annual": "semi"}.get(item["report_type"], item["report_type"])
                end = {"annual": "12-31", "semi": "06-30", "q1": "03-31", "q3": "09-30"}[kind]
                db.add(ReportDocument(id=number, ts_code=item["ts_code"], report_year=item["report_year"], report_type=kind,
                                      period_end=f"{item['report_year']}-{end}", disclosure_date=item["disclosure_date"],
                                      title=item["title"], pdf_url=item["source_url"], local_path=str(original), file_sha256=item["sha256"]))
        results = []
        for item in samples:
            number = 92000 + next(i for i, s in enumerate(catalog["samples"]) if s["sample_id"] == item["sample_id"])
            prepared = await prepare_report_evidence(number, item["ts_code"], template=item["template"], as_of=datetime.now(timezone.utc))
            record = {"sample_id": item["sample_id"], "pdf_sha256": item["sha256"], "preparation": prepared}
            if args.run_model:
                created = await create_run(TEST_ACTOR, StartAnalysis(build_id=prepared["build_id"], request_key=uuid4()))
                record["run_id"] = created["run_id"]
                print(json.dumps({"sample_id": item["sample_id"], "run_id": created["run_id"], "event": "model_run_registered"}), flush=True)
                run = await claim_job("isolated-pilot-proof", only_run_id=UUID(created["run_id"]))
                if run is None or str(run.id) != created["run_id"]:
                    raise ValueError("ISOLATED_QUEUE_NOT_EXCLUSIVE")
                await execute(run)
                record["analysis"] = await get_run(TEST_ACTOR, run.id)
            results.append(record)
            print(json.dumps({"sample_id": item["sample_id"], "build_id": prepared["build_id"],
                              "status": record.get("analysis", {}).get("status", "prepared")}), flush=True)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x") as target:
            json.dump({"samples": results, "public_complete": 0, "professional_reviews": 0,
                       "real_model_requested": args.run_model}, target, ensure_ascii=False, indent=2)
    finally:
        await async_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path("backend/tests/fixtures/full_analysis_pilot_v1.json"))
    parser.add_argument("--pdf-dir", type=Path, default=Path("/private/tmp/panxiao-g1-originals/golden"))
    parser.add_argument("--sample", action="append")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-model", action="store_true")
    args = parser.parse_args()
    dsn = os.environ.get("FULL_REPORT_TEST_DATABASE_URL", "")
    url = make_url(dsn)
    socket = url.query.get("host")
    if (url.drivername != "postgresql+asyncpg" or url.host is not None or url.password is not None
            or not isinstance(socket, str) or not Path(socket).is_dir() or Path(socket).stat().st_mode & 0o077
            or not Path(socket).resolve().is_relative_to('/private/tmp')
            or not Path(socket).parent.name.startswith('panxiao-full-analysis.')):
        raise SystemExit("Fresh owner-only local PostgreSQL socket required.")
    os.environ["DATABASE_URL"] = dsn
    asyncio.run(verify(args))


if __name__ == "__main__":
    main()
