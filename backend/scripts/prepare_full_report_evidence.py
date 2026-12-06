"""Prepare a registered report's full-page evidence in an isolated parser process."""
import argparse
import asyncio
import json
import logging
from datetime import datetime, timezone

from app.core.database import async_engine
from app.services.full_report.preparation import prepare_report_evidence


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-id", type=int, required=True)
    parser.add_argument("--ts-code", required=True)
    parser.add_argument("--template", choices=("bank", "non_financial"), required=True)
    parser.add_argument("--as-of", type=datetime.fromisoformat, default=None)
    args = parser.parse_args()
    try:
        result = await prepare_report_evidence(
            args.report_id, args.ts_code, template=args.template, as_of=args.as_of or datetime.now(timezone.utc),
        )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, TimeoutError, OSError) as exc:
        logging.error("Full-report preparation failed error_class=%s", type(exc).__name__)
        print(json.dumps({"status": "failed", "error_code": str(exc) if isinstance(exc, ValueError) else "SOURCE_UNAVAILABLE"}))
        return 1
    finally:
        await async_engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(asyncio.run(main()))
