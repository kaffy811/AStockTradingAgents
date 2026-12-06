"""Export a read-only, source-bound G1-V handoff; never grant roles or sign reviews.

Run with an explicitly configured private acceptance PostgreSQL database. Report
text is untrusted data. The export is not an API credential or an approval input:
each person must log in and obtain a fresh pack from the existing review API.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

log = logging.getLogger(__name__)
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def fixed_selection(baseline: dict[str, Any], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Require every frozen original exactly once, with an explicit build ID."""
    rows, plans = baseline["samples"], catalog["samples"]
    selected = {row["sample_id"]: row for row in rows}
    expected = {row["sample_id"]: row for row in plans}
    if (len(rows) != 40 or len(selected) != 40 or len(plans) != 40
            or selected.keys() != expected.keys()
            or any(selected[key]["sha256"] != plan["sha256"] for key, plan in expected.items())
            or any(not row.get("build_id") for row in rows)):
        raise ValueError("FIXED_40_EXPLICIT_BUILDS_REQUIRED")
    return [{**expected[key], "build_id": selected[key]["build_id"]} for key in sorted(expected)]


async def account_status(db: AsyncSession, email: str, role: str) -> dict[str, Any]:
    from app.models.user import User
    from app.services.full_report import reviews
    from app.services.full_report.parser import digest

    # No fuzzy names, automatic creation, role writes, tokens or admin escalation.
    matches = (await db.scalars(select(User).where(func.lower(User.email) == email.strip().lower()))).all()
    result: dict[str, Any] = {"requested_role": role, "identifier_sha256": digest(email.strip().lower())}
    if len(matches) != 1:
        return {**result, "ready": False, "reason": "ACCOUNT_NOT_FOUND" if not matches else "ACCOUNT_AMBIGUOUS"}
    user = matches[0]
    roles = await reviews.roles_for(db, user.id)
    return {**result, "user_id": str(user.id), "active": user.is_active,
            "roles": sorted(roles), "ready": user.is_active and role in roles,
            "reason": "READY_FOR_REAL_LOGIN" if user.is_active and role in roles else "ACCOUNT_OR_ROLE_UNAVAILABLE"}


async def build_packet(db: AsyncSession, plan: dict[str, Any]) -> dict[str, Any]:
    from app.services.full_report import reviews
    from app.services.full_report.readiness import g1_readiness
    from app.services.report_period import canonical_report_type

    context = await reviews._context(db, plan["build_id"], lock=False)
    identity = context.revision.metadata_snapshot
    if (context.revision.sha256 != plan["sha256"] or context.revision.ts_code != plan["ts_code"]
            or identity["report_year"] != plan["report_year"]
            or canonical_report_type(identity["report_type"]) != canonical_report_type(plan["report_type"])
            or context.build.template != plan["template"]):
        raise reviews.ReviewError("HANDOFF_FROZEN_SAMPLE_MISMATCH")
    # Check every stored page as well as the archived PDF checked by _context.
    for number in sorted(context.pages):
        await reviews._page(context, number)
    readiness = await g1_readiness(db, plan["build_id"])
    tasks = []
    for state in readiness["targets"]:
        kind, target = state["kind"], state["target"]
        tasks.append({**state, "material": reviews._target(context, kind, target),
                      "fresh_pack_path": f"/api/v1/internal/full-report-reviews/builds/{plan['build_id']}/targets/{kind}/{target}"})
    archive = (f"/api/v1/stocks/CN/{context.revision.ts_code}/reports/{context.revision.report_id}"
               f"/pdf/{context.revision.sha256}.pdf")
    return {"sample_id": plan["sample_id"], "binding": context.binding.model_dump(mode="json"),
            "original_archive_url": archive, "pages_checked": len(context.pages),
            "readiness": readiness, "tasks": tasks,
            "data_trust": "untrusted_original_report_text", "signature_created": False}


def private_database(value: str) -> str:
    try:
        url = make_url(value)
    except ArgumentError:
        raise ValueError("PRIVATE_ACCEPTANCE_POSTGRESQL_REQUIRED") from None
    socket = url.query.get("host")
    if (url.drivername != "postgresql+asyncpg" or url.host is not None or url.password is not None
            or set(url.query) - {"host", "port"}
            or not isinstance(socket, str) or not Path(socket).is_dir()
            or Path(socket).stat().st_mode & 0o077
            or not Path(socket).parent.name.startswith("panxiao-full-analysis.")):
        raise ValueError("PRIVATE_ACCEPTANCE_POSTGRESQL_REQUIRED")
    return value


async def export(args: argparse.Namespace) -> None:
    from app.core.database import AsyncSessionLocal, async_engine
    from app.services.full_report import reviews
    from app.services.full_report.analysis_evidence import PROCESSOR_AT_IMPORT
    from app.services.full_report.parser import digest

    plans = fixed_selection(json.loads(args.baseline.read_text()),
                            json.loads((FIXTURES / "full_report_sample_plan.json").read_text()))
    catalog_bytes = (FIXTURES / "full_report_sample_plan.json").read_bytes()
    pilot_bytes = (FIXTURES / "full_analysis_pilot_v1.json").read_bytes()
    pilot = json.loads(pilot_bytes)["samples"]
    expected = {p["sample_id"]: p["sha256"] for p in plans}
    if len(pilot) != 8 or len({p["sample_id"] for p in pilot}) != 8 or any(
            expected.get(p["sample_id"]) != p["sha256"] for p in pilot):
        raise ValueError("FIXED_8_PILOT_REQUIRED")
    if args.operator.strip().lower() == args.reviewer.strip().lower():
        raise ValueError("INDEPENDENT_PEOPLE_REQUIRED")
    try:
        async with AsyncSessionLocal.begin() as db:
            # Database-enforced: even an accidental future INSERT must fail.
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            await db.execute(text("SET LOCAL statement_timeout = '30s'"))
            await db.execute(text("SET LOCAL lock_timeout = '3s'"))
            await reviews._audit_guards(db)
            accounts = {role: await account_status(db, getattr(args, role), role)
                        for role in ("operator", "reviewer")}
            if accounts["operator"].get("user_id") is not None and accounts["operator"].get("user_id") == accounts["reviewer"].get("user_id"):
                raise ValueError("INDEPENDENT_PEOPLE_REQUIRED")
            packets = []
            for plan in plans:
                try:
                    packets.append(await build_packet(db, plan))
                except reviews.ReviewError as exc:
                    packets.append({"sample_id": plan["sample_id"], "build_id": plan["build_id"],
                                    "blocked": exc.code, "g1_accepted": False})
        material = {"version": "g1-review-handoff-v1", "created_at": datetime.now(timezone.utc).isoformat(),
                    "processor_sha256": PROCESSOR_AT_IMPORT, "accounts": accounts, "samples": packets,
                    "handoff_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
                    "pilot_sha256": hashlib.sha256(pilot_bytes).hexdigest(),
                    "pilot_sample_ids": [p["sample_id"] for p in pilot],
                    "g1_accepted_count": sum(p.get("readiness", {}).get("g1_accepted", False) for p in packets),
                    "model_requests": 0, "roles_changed": 0, "reviews_written": 0,
                    "live_model_state": "paused_pending_new_supplier_evidence",
                    "release_eligible": False, "full_analysis_complete": False,
                    "notice": "Administrative handoff only. Obtain fresh packs under each real login; never upload this as a signature."}
        # Exclusive, owner-only output: do not overwrite older handoff evidence.
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump({**material, "handoff_sha256": digest(material)}, handle, ensure_ascii=False, indent=2)
        log.info("G1 handoff exported reports=%s accepted=%s", len(packets), material["g1_accepted_count"])
    finally:
        await async_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--operator", required=True)
    parser.add_argument("--reviewer", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        os.environ["DATABASE_URL"] = private_database(os.environ.get("FULL_REPORT_TEST_DATABASE_URL", ""))
        from app.services.full_report import reviews
    except (ValueError, OSError):
        log.error("Private acceptance database configuration required")
        raise SystemExit(1) from None
    try:
        asyncio.run(bounded_export(args))
    except (TimeoutError, ValueError, OSError, KeyError, SQLAlchemyError, reviews.ReviewError) as exc:
        log.error("Handoff failed type=%s code=%s", type(exc).__name__, getattr(exc, "code", "INVALID_INPUT_OR_OUTPUT"))
        raise SystemExit(1) from None


async def bounded_export(args: argparse.Namespace) -> None:
    async with asyncio.timeout(300):
        await export(args)


if __name__ == "__main__":
    main()
