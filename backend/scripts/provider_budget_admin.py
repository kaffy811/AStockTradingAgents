"""Privileged finite budget approval; dry-run unless --approve is explicit."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.services.provider_request_budget import approve_policy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daily-limit", type=int, required=True)
    parser.add_argument("--minute-limit", type=int, required=True)
    parser.add_argument("--valid-from", type=datetime.fromisoformat, required=True)
    parser.add_argument("--valid-until", type=datetime.fromisoformat, required=True)
    parser.add_argument("--manifest-hash", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--approve", action="store_true")
    args = parser.parse_args()
    if not args.approve:
        print(
            json.dumps(
                {
                    "approved": False,
                    "daily_limit": args.daily_limit,
                    "minute_limit": args.minute_limit,
                    "valid_until": args.valid_until.isoformat(),
                    "provider_calls": 0,
                }
            )
        )
        return
    if not settings.tushare_account_ref or not settings.tushare_token:
        parser.error("SERVER_ACCOUNT_CONFIG_REQUIRED")
    key = asyncio.run(
        approve_policy(
            AsyncSessionLocal,
            account_ref=settings.tushare_account_ref,
            token=settings.tushare_token,
            daily_limit=args.daily_limit,
            minute_limit=args.minute_limit,
            valid_from=args.valid_from,
            valid_until=args.valid_until,
            approved_by=args.actor,
            manifest_hash=args.manifest_hash,
        )
    )
    print(json.dumps({"approved": True, "policy_id": key, "provider_calls": 0}))


if __name__ == "__main__":
    main()
