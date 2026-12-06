"""Run persistent internal analysis jobs; migrations and originals must exist first."""
from __future__ import annotations

import argparse
import asyncio
import logging
import socket
from uuid import uuid4

from app.core.database import async_engine
from app.services.full_report.analysis_engine import execute
from app.services.full_report.analysis_store import claim_job
from app.services.full_report.reviews import ReviewError

log = logging.getLogger(__name__)


async def work(once: bool) -> None:
    worker = f"{socket.gethostname()[:45]}:{uuid4()}"
    try:
        while True:
            try:
                run = await claim_job(worker)
                if run:
                    log.info("Processing internal full report run=%s generation=%s", run.id, run.generation)
                    async with asyncio.timeout(7200):
                        await execute(run)
            except ReviewError as exc:
                log.warning("Full report worker stopped operation code=%s", exc.code)
                run = None
            except Exception as exc:
                # Never print SQL parameters, source text, question or provider body.
                log.error("Full report worker operation failed type=%s", type(exc).__name__)
                run = None
            if once:
                return
            if not run:
                await asyncio.sleep(3)
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(work(args.once))
