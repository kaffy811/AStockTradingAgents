"""Offline administrative verification import/publication; no LLM or worker.

Run against an explicitly selected environment. Import is not activation; each
publish/withdraw requires a separate command and a current event ID. Documents
are parsed as bounded JSON, never imported as Python or executed as commands.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.services.full_report.beta_contracts import RegisterAssessment, ReleaseChange
from app.services.full_report.beta_store import change_release, register
from app.services.full_report.reviews import ReviewError

log = logging.getLogger(__name__)


async def main(args: argparse.Namespace) -> None:
    try:
        if args.command == "assess":
            with args.input.open("rb") as handle:
                raw = handle.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("verification import exceeds limit")
            request = RegisterAssessment.model_validate(json.loads(raw))
            result = await register(args.actor, request)
        else:
            request = ReleaseChange(request_key=args.request_key, expected_previous_id=args.previous,
                                    action=args.command, reason=args.reason)
            result = await change_release(args.actor, args.assessment, request)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ReviewError, ValidationError, ValueError, OSError, SQLAlchemyError) as exc:
        log.error("Beta administration stopped type=%s code=%s", type(exc).__name__, getattr(exc, "code", "INPUT_OR_DATABASE_FAILURE"))
        raise SystemExit(1) from None
    finally:
        from app.core.database import async_engine
        await async_engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", type=UUID, required=True, help="existing administrator owning the internal run")
    commands = parser.add_subparsers(dest="command", required=True)
    assess = commands.add_parser("assess")
    assess.add_argument("--input", type=Path, required=True, help="private RegisterAssessment JSON, no secrets")
    for action in ("publish", "withdraw"):
        command = commands.add_parser(action)
        command.add_argument("--assessment", type=UUID, required=True)
        command.add_argument("--request-key", type=UUID, default=None, required=True)
        command.add_argument("--previous", type=UUID)
        command.add_argument("--reason", required=True)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main(parser.parse_args()))
