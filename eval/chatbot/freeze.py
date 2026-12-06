"""Explicit, local source freeze. Never stages, restores or edits business files."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
EXCLUDED = ("HKNA/update_report/assets/", "deliverables/")

def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)

def main():
    state = HERE / ".state"
    if (state / "active.json").exists():
        raise SystemExit("Existing freeze retained. Do not replace without user approval.")
    paths = sorted(set(p.decode() for p in git("ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0") if p))
    selected, artifacts, deleted = [], [], []
    for name in paths:
        if name.startswith("eval/chatbot/"):
            continue
        path = ROOT / name
        if not path.exists() and not path.is_symlink():
            deleted.append(name)
            continue
        if path.is_symlink():
            row = {"path": name, "kind": "symlink", "target": os.readlink(path), "sha256": hashlib.sha256(os.readlink(path).encode()).hexdigest(), "bytes": path.lstat().st_size}
        elif path.is_file():
            row = {"path": name, "kind": "file", "sha256": digest(path), "bytes": path.stat().st_size}
        else:
            continue
        (artifacts if name.startswith(EXCLUDED) else selected).append(row)
    body = {"files": selected, "deleted": deleted}
    source_id = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    prior_summary = HERE / "reports/freeze_summary.json"
    if prior_summary.exists() and json.loads(prior_summary.read_text()).get("source_id") != source_id:
        raise SystemExit("Source differs from the approved freeze. Request approval for a new baseline; no snapshot created.")
    destination = state / source_id[:16]
    source = destination / "source"
    source.mkdir(parents=True)
    for row in selected:
        target = source / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        original = ROOT / row["path"]
        if row["kind"] == "symlink":
            # No source freeze may silently follow links outside the repository.
            resolved = original.resolve()
            if not resolved.is_relative_to(ROOT):
                raise RuntimeError(f"External symlink requires explicit handling: {row['path']}")
            target.symlink_to(row["target"])
        else:
            shutil.copy2(original, target)
            if digest(target) != row["sha256"] or digest(original) != row["sha256"]:
                raise RuntimeError(f"Concurrent source mutation: {row['path']}")
            target.chmod(0o444)
    manifest = {"schema": "chatbot_eval_freeze.v1", "source_id": source_id,
        "head": git("rev-parse", "HEAD").decode().strip(),
        "branch_at_freeze": git("branch", "--show-current").decode().strip(),
        "binding": "immutable source copy including tracked and untracked business files; not HEAD alone",
        "excluded_artifact_prefixes": list(EXCLUDED), "files": selected, "deleted": deleted,
        "artifact_manifest_sha256": hashlib.sha256(json.dumps(artifacts, sort_keys=True).encode()).hexdigest(),
        "artifact_count": len(artifacts), "artifact_bytes": sum(r["bytes"] for r in artifacts)}
    destination.joinpath("manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    destination.joinpath("excluded_artifacts.json").write_text(json.dumps(artifacts, ensure_ascii=False, indent=2) + "\n")
    active = {"source_id": source_id, "directory": str(destination.relative_to(HERE)), "source": str(source.relative_to(HERE))}
    state.joinpath("active.json").write_text(json.dumps(active, indent=2) + "\n")
    reports = HERE / "reports"
    reports.mkdir(exist_ok=True)
    summary = {k:v for k,v in manifest.items() if k != "files"}
    summary.update(source_file_count=len(selected), source_bytes=sum(r["bytes"] for r in selected))
    reports.joinpath("freeze_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"source_id": source_id, "source_files": len(selected), "source_bytes": sum(r["bytes"] for r in selected), "excluded_artifacts": len(artifacts), "excluded_bytes": sum(r["bytes"] for r in artifacts)}, ensure_ascii=False))

if __name__ == "__main__":
    main()
