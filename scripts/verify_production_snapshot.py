"""Verify saved production files without importing application code."""
from pathlib import Path
import hashlib
import json

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "production-snapshot.json").read_text())
failures = []
counts = {}
for section in ("backend", "frontend"):
    files = manifest[section]
    counts[section] = len(files)
    for relative, expected in files.items():
        target = root / relative
        if not target.is_file():
            failures.append({"file": relative, "reason": "missing"})
        elif hashlib.sha256(target.read_bytes()).hexdigest() != expected:
            failures.append({"file": relative, "reason": "sha256 mismatch"})
print(json.dumps({"verified": not failures, "files": counts, "failures": failures}, indent=2))
raise SystemExit(1 if failures else 0)
