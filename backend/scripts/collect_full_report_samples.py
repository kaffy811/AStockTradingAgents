"""Resolve the versioned G0 sample plan against official report discovery."""
import argparse
import asyncio
import json
import hashlib
import re
from pathlib import Path

import httpx
from pypdf import PdfReader

from app.services.cninfo_report_discovery_agent import cninfo_report_discovery_agent
from app.services.report_document_classifier import formal_report_title
from app.services.company_v2_report_pdf_service import validate_cninfo_pdf_url


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=Path("tests/fixtures/full_report_sample_plan.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--download-dir", type=Path)
    parser.add_argument("--reuse-sources", action="store_true")
    args = parser.parse_args()
    plan = json.loads(args.plan.read_text())
    semaphore = asyncio.Semaphore(2)

    async def collect(code: str) -> dict:
        issuer = [row for row in plan["samples"] if row["ts_code"] == code]
        async with semaphore:
            try:
                async with asyncio.timeout(60):
                    result = await cninfo_report_discovery_agent.discover(
                        market="CN", symbol=code.split(".")[0], company_name=issuer[0]["company_name"],
                        start_year=2023, end_year=2025,
                    )
                return {"ts_code": code, "reports": result.get("reports", []), "error_code": result.get("error_code")}
            except Exception as exc:
                return {"ts_code": code, "reports": [], "error_code": type(exc).__name__}

    results = [] if args.reuse_sources else await asyncio.gather(*(collect(code) for code in sorted({row["ts_code"] for row in plan["samples"]})))
    for row in plan["samples"]:
        if args.reuse_sources:
            continue
        result = next(item for item in results if item["ts_code"] == row["ts_code"])
        candidates = [report for report in result["reports"] if (
            report.get("report_year") == row["report_year"] and report.get("report_type") == row["report_type"]
            and formal_report_title(report.get("title")) == (row["report_year"], row["report_type"])
        )]
        if candidates:
            selected = sorted(candidates, key=lambda report: report.get("announcement_date") or "", reverse=True)[0]
            if row.get("source_url") != selected.get("pdf_url"):
                row.pop("sha256", None)
                row.pop("physical_pages", None)
                row["annotation_status"] = "pending"
            row["source_url"] = selected.get("pdf_url")
            row["disclosure_date"] = selected.get("announcement_date")
            row["title"] = selected.get("title")
        row["source_status"] = "source_found" if row["source_url"] else "source_unavailable"
        row["source_error"] = result["error_code"]
    if args.download_dir:
        args.download_dir.mkdir(parents=True, exist_ok=True)

        async def download(row: dict) -> None:
            if not re.fullmatch(r"\d{6}\.(?:SH|SZ|BJ)-20\d{2}-(?:annual|semi_annual|q1|q3)", row["sample_id"]):
                raise ValueError("invalid sample identifier")
            if not validate_cninfo_pdf_url(row.get("source_url") or "")[0]:
                row["download_status"] = "source_unavailable"
                return
            async with semaphore:
                try:
                    path = args.download_dir / f"{row['sample_id']}.pdf"
                    if row.get("sha256") and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]:
                        row["download_status"] = "downloaded"
                        return
                    content = bytearray()
                    async with httpx.AsyncClient(timeout=40, follow_redirects=False) as client:
                        async with client.stream("GET", row["source_url"]) as response:
                            response.raise_for_status()
                            async for chunk in response.aiter_bytes():
                                content.extend(chunk)
                                if len(content) > 80 * 1024 * 1024:
                                    raise ValueError("RESOURCE_LIMIT")
                    if not content.startswith(b"%PDF-"):
                        raise ValueError("INVALID_PDF")
                    actual_hash = hashlib.sha256(content).hexdigest()
                    if row.get("sha256") and row["sha256"] != actual_hash:
                        raise ValueError("SOURCE_REVISION_CHANGED")
                    path.write_bytes(content)
                    row["sha256"] = actual_hash
                    row["physical_pages"] = len(PdfReader(path).pages)
                    row["download_status"] = "downloaded"
                except Exception as exc:
                    row["download_status"] = "failed"
                    row["download_error"] = type(exc).__name__

        await asyncio.gather(*(download(row) for row in plan["samples"]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as target:
        json.dump(plan, target, ensure_ascii=False, indent=2)
    print(json.dumps({"planned": len(plan["samples"]), "sources_found": sum(bool(row["source_url"]) for row in plan["samples"]),
                      "financial_review_completed": 0}))


if __name__ == "__main__":
    asyncio.run(main())
