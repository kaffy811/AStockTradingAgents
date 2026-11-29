"""Verify one durable Gemini cold-call receipt from inside the candidate container."""
from __future__ import annotations

import argparse
import asyncio
import os
import re

from sqlalchemy import text

from app.core.config import settings
from app.core.database import AsyncSessionLocal

_VERIFY = text("""
    SELECT EXISTS (
        SELECT 1 FROM report_analysis_traces AS trace
        JOIN report_analysis_trace_stages AS s0 USING (trace_id)
        JOIN report_analysis_trace_stages AS s6 USING (trace_id)
        JOIN report_analysis_trace_stages AS s7 USING (trace_id)
        WHERE trace.request_id = :request_id AND trace.git_sha = :commit
          AND trace.runtime_image_identity = :image AND trace.requested_report_id = :report_id
          AND NOT trace.trace_persistence_failed
          AND trace.final_status IN ('completed', 'partial_success')
          AND trace.completed_at BETWEEN now() - interval '5 minutes' AND now()
          AND s0.stage_name = 'S0' AND s0.status = 'completed'
          AND s0.input_payload->'force_refresh' = 'true'::jsonb
          AND s0.input_payload->>'release_smoke_nonce' = :nonce
          AND s6.stage_name = 'S6' AND s6.status = 'completed' AND s6.error_code IS NULL
          AND s6.payload->'model_call' = jsonb_build_object(
              'provider', 'gemini', 'model', CAST(:model AS text), 'upstream_model', CAST(:model AS text),
              'attempts', 1, 'successes', 1
          )
          AND s7.stage_name = 'S7' AND s7.status = 'completed' AND s7.error_code IS NULL
    )
""")


async def verify_receipt(*, request_id: str, nonce: str, report_id: int, model: str,
                         commit: str, image: str, release_id: str) -> bool:
    if (not re.fullmatch(r"[a-f0-9]{32}", request_id) or not re.fullmatch(r"[a-f0-9]{32}", nonce)
            or settings.deployment_release_id != release_id
            or os.getenv("GIT_SHA") != commit or os.getenv("IMAGE_DIGEST") != image):
        return False
    async with asyncio.timeout(4), AsyncSessionLocal() as db:
        return bool(await db.scalar(_VERIFY, {"request_id": request_id, "nonce": nonce, "report_id": report_id,
                                             "model": model, "commit": commit, "image": image}))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("request-id", "nonce", "model", "commit", "image", "release-id"):
        parser.add_argument(f"--{field}", required=True)
    parser.add_argument("--report-id", required=True, type=int)
    try:
        verified = asyncio.run(verify_receipt(**vars(parser.parse_args())))
    except Exception:
        verified = False
    print("GEMINI_COLD_CALL_VERIFIED" if verified else "GEMINI_COLD_CALL_UNVERIFIED")
    return 0 if verified else 1


if __name__ == "__main__":
    raise SystemExit(main())
