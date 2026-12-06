"""R1/R2 check-only finite plan. No dispatch/approval option and no credentials."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.ai_engine_v2.beta_equity_source import BetaSourceProfile, plan_requests


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--phase", choices=("metadata", "first_close", "second_close"), required=True)
    parser.add_argument("--target-date", type=date.fromisoformat)
    parser.add_argument("--window-start", type=datetime.fromisoformat, required=True)
    parser.add_argument("--window-end", type=datetime.fromisoformat, required=True)
    parser.add_argument("--max-requests", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw = args.profile.read_bytes()
        if len(raw) > 128 * 1024:
            raise ValueError("BETA_PROFILE_TOO_LARGE")
        profile = BetaSourceProfile.model_validate_json(raw)
        if profile.account_ref is not None and args.profile.stat().st_mode & 0o077:
            raise ValueError("BOUND_PROFILE_MUST_STAY_SERVER_PRIVATE")
        plan = plan_requests(profile, phase=args.phase, target_day=args.target_date,
            window_start=args.window_start, window_end=args.window_end,
            now=datetime.now(timezone.utc), max_requests=args.max_requests)
        if any(p.is_symlink() for p in (args.output, *args.output.absolute().parents)):
            raise ValueError("BETA_OUTPUT_SYMLINK_FORBIDDEN")
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps({"check_only": True, "planned_requests": plan["planned_requests"],
            "max_requests": plan["max_requests"], "manifest_sha256": plan["manifest_sha256"],
            "executable": False, "provider_calls": 0, "model_calls": 0}))
        return 0
    except Exception:
        print(json.dumps({"error": "BETA_PLAN_REJECTED", "provider_calls": 0, "model_calls": 0}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
