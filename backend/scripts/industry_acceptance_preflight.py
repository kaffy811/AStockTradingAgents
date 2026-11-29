"""Prepare acceptance findings without source calls, quota writes or flag changes."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.industry_acceptance_preflight import preflight


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = preflight(
        manifest_path=args.manifest,
        expected_sha256=args.manifest_sha256,
        archive_path=args.archive,
        key_path=args.key_file,
        inventory_path=args.inventory,
    )
    output = args.output.absolute()
    if (
        not output.parent.is_dir()
        or output.parent.stat().st_uid != os.getuid()
        or output.parent.stat().st_mode & 0o077
    ):
        parser.error("PRIVATE_OUTPUT_DIRECTORY_REQUIRED")
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", closefd=False) as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(fd)
    finally:
        os.close(fd)
    # Full report stays where the operator selected; no tags or metadata stdout.
    print(
        json.dumps(
            {
                "report_saved": True,
                "output": str(output),
                "provider_calls": 0,
                "model_calls": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
