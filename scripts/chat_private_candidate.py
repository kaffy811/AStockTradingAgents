"""Server-side PRIVATE build/probe only. Never switches the production proxy.

Run as the existing server administrator with a hash-verified fixed package.
Runtime configuration stays on the host. All model/provider credentials are
blank in the private containers. Only existing shared-market DB rows are read.
"""
from __future__ import annotations

import argparse
import fcntl
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import time
from urllib.request import urlopen


def main() -> int:
    try:
        lock_fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        lock_fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path, required=True)
    args = parser.parse_args()
    package = args.package.resolve()
    request = json.loads((package / "request.json").read_text())
    commit = request["commit"]
    if os.geteuid() != 0 or not re.fullmatch(r"[a-f0-9]{40}", commit):
        raise ValueError("FIXED_COMMIT_AND_EXISTING_ADMIN_REQUIRED")
    release = "chat-g23-" + commit[:12]
    target = Path("/opt/tradingagents/releases") / release
    target.mkdir(mode=0o700, exist_ok=False)
    log = (target / "private.log").open("ab")
    created: list[str] = []
    network = "panxiao-g23-" + commit[:12]
    api, frontend = network + "-api", network + "-front"
    proof = {"release_id": release, "commit": commit, "production_traffic_switched": False,
             "model_calls": 0, "provider_calls": 0, "new_migrations": 0}

    def run(command: list[str], *, timeout: int = 180) -> bytes:
        result = subprocess.run(command, capture_output=True, timeout=timeout, env={**os.environ, "DOCKER_BUILDKIT": "0"})
        log.write(result.stdout); log.write(result.stderr); log.flush()
        if result.returncode:
            raise RuntimeError("PRIVATE_COMMAND_FAILED:" + command[0])
        return result.stdout

    def inspect(name: str) -> dict:
        # Never log or export raw container configuration.
        return json.loads(subprocess.check_output(["docker", "inspect", name], timeout=15))[0]

    def public_ready() -> dict:
        with urlopen("https://aastock.cloud/api/v1/health/ready", timeout=15) as response:
            result = json.load(response)
        return {key: result.get(key) for key in ("release_id", "schema_version", "status", "report_qa_enabled")}

    try:
        before = public_ready()
        backend = inspect("aastock-mvp-backend-1")
        old_frontend = inspect("aastock-mvp-frontend-1")
        if (backend["Image"] != request["base_images"]["backend"] or old_frontend["Image"] != request["base_images"]["frontend"]
                or before["release_id"] != request["base_release_id"] or before["report_qa_enabled"] is not False):
            raise ValueError("PRODUCTION_BASELINE_CHANGED")
        context = target / "context"; context.mkdir()
        for name, expected in (("runtime.tar.gz", request["runtime_sha256"]), ("frontend-dist.tar.gz", request["frontend_sha256"])):
            source = package / name
            if sha256(source.read_bytes()).hexdigest() != expected:
                raise ValueError("FIXED_PACKAGE_HASH_MISMATCH")
            with tarfile.open(source) as archive:
                members = archive.getmembers()
                if sum(row.size for row in members) > 50_000_000:
                    raise ValueError("PACKAGE_SIZE_EXCEEDED")
                for row in members:
                    if (Path(row.name).is_absolute() or ".." in Path(row.name).parts
                            or not (row.name.startswith(("app/", "dist/", "scripts/")) or (row.name == 'dist' and row.isdir())) or not (row.isfile() or row.isdir())):
                        raise ValueError("PACKAGE_PATH_INVALID")
                    output = context / row.name
                    if row.isdir(): output.mkdir(parents=True, exist_ok=True)
                    else:
                        output.parent.mkdir(parents=True, exist_ok=True)
                        output.write_bytes(archive.extractfile(row).read())
        for path, expected in request["runtime_files"].items():
            if sha256((context / path).read_bytes()).hexdigest() != expected:
                raise ValueError("RUNTIME_FILE_HASH_MISMATCH")
        images = {}
        for kind in ("backend", "frontend"):
            recipe = context / ("Dockerfile." + kind)
            tag_base = request['base_tags'][kind]
            if not re.fullmatch(r'panxiao-(?:backend|frontend):[a-f0-9]{12}', tag_base) or inspect(tag_base)['Id'] != request['base_images'][kind]:
                raise ValueError('BASE_TAG_DIGEST_MISMATCH')
            extra = "COPY app/ /app/app/\nCOPY scripts/ /app/scripts/\n" if kind == "backend" else "COPY dist/ /usr/share/nginx/html/\n"
            recipe.write_text("FROM " + tag_base + "\nLABEL org.opencontainers.image.revision=\"" + commit + "\"\n" + extra)
            tag = "panxiao-" + kind + ":" + commit[:12]
            run(["docker", "build", "--network", "none", "--pull=false", "-f", str(recipe), "-t", tag, str(context)], timeout=300)
            images[kind] = inspect(tag)["Id"]
        env = dict(value.split("=", 1) for value in backend["Config"]["Env"] if "=" in value)
        env.update(DEPLOYMENT_RELEASE_ID=release, RELEASE_ID=release, GIT_SHA=commit, DEPLOYMENT_SHA=commit, PI_CANARY_SNAPSHOT_PATH="")
        for key in ("GEMINI_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY_STAGING", "TUSHARE_TOKEN", "BROKER_POLICY_CORPUS_PATH"):
            env[key] = ""
        for key in ("ENABLE_CREATE_ALL", "ENABLE_REPORT_QA", "ENABLE_REPORT_RAG", "FULL_ANALYSIS_BETA_ENABLED",
                    "FULL_ANALYSIS_USER_ENABLED", "FULL_ANALYSIS_USER_OPEN_ENROLLMENT", "FULL_ANALYSIS_PAID_EXECUTION_ENABLED",
                    "COMPANY_V2_FINANCIAL_FUSION_ENABLED", "COMPANY_V2_FINANCIAL_FUSION_AUTO_RUN", "COMPANY_V2_FINANCIAL_FUSION_WORKER_ENABLED",
                    "COMPANY_V2_FINANCIAL_FUSION_STAGE3_AUTHORIZED", "PI_AGENT_SHADOW_ENABLED"):
            env[key] = "false"
        if env.get("FULL_ANALYSIS_PHASE_TOKEN_CAP") != "10000000" or any("\n" in value for value in env.values()):
            raise ValueError("BUDGET_OR_CONFIGURATION_INVALID")
        envfile = target / "private.env"
        envfile.write_text("".join(key + "=" + value + "\n" for key, value in env.items())); envfile.chmod(0o600)
        # Append public immutable build assets, never rewrite/delete an old asset.
        asset_mount = next(row for row in old_frontend["Mounts"] if row["Destination"] == "/usr/share/nginx/html/assets")
        shared = Path(asset_mount["Source"])
        if not str(shared).startswith("/opt/tradingagents/release-assets-"): raise ValueError("SHARED_ASSET_MOUNT_UNKNOWN")
        for source in (context / "dist/assets").iterdir():
            dest = shared / source.name
            if not source.is_file() or dest.is_symlink(): raise ValueError("ASSET_PATH_INVALID")
            if dest.exists():
                if sha256(dest.read_bytes()).digest() != sha256(source.read_bytes()).digest(): raise ValueError("ASSET_COLLISION")
            else:
                with dest.open("xb") as output: output.write(source.read_bytes())
                dest.chmod(0o644)
        run(["docker", "network", "create", network]); created.append("network:" + network)
        mounts = [argument for row in backend["Mounts"] if row["Type"] == "bind"
                  for argument in ("-v", row["Source"] + ":" + row["Destination"] + ":ro")]
        run(["docker", "run", "-d", "--name", api, "--network", network, "--network-alias", "backend",
             "-p", "127.0.0.1:18500:8000", "--env-file", str(envfile), *mounts, "--entrypoint", "/app/.venv/bin/python",
             images["backend"], "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"])
        created.append(api)
        names = list(backend["NetworkSettings"]["Networks"])
        run(["docker", "network", "connect", next((name for name in names if "staging" in name), names[0]), api])
        run(["docker", "run", "-d", "--name", frontend, "--network", network, "-p", "127.0.0.1:18580:80",
             "-v", str(shared) + ":/usr/share/nginx/html/assets:ro", images["frontend"]]); created.append(frontend)
        for _ in range(45):
            try:
                with urlopen("http://127.0.0.1:18580/api/v1/health/ready", timeout=2) as response:
                    ready = json.load(response)
                if ready.get("status") == "ready" and ready.get("release_id") == release: break
            except Exception: pass
            time.sleep(1)
        else: raise ValueError("PRIVATE_CANDIDATE_NOT_READY")
        if ready.get('schema_version') != request['expected_schema']:
            raise ValueError('PRIVATE_SCHEMA_MISMATCH')
        verify = "import hashlib,json;from pathlib import Path;expected=json.loads(" + repr(json.dumps(request['runtime_files'])) + ");assert all(hashlib.sha256((Path('/app')/name).read_bytes()).hexdigest()==value for name,value in expected.items());print(json.dumps({'runtime_hashes_verified':len(expected)}))"
        proof.update(json.loads(run(['docker','exec',api,'/app/.venv/bin/python','-c',verify]).decode().strip().splitlines()[-1]))
        pin = {"release_id": release, "commit": commit, "backend_image": images["backend"], "frontend_image": images["frontend"],
               "schema_version": ready["schema_version"], "origin": "http://127.0.0.1:18580", "environment": "private_candidate",
               "index_sha256": sha256((context / "dist/index.html").read_bytes()).hexdigest()}
        (target / "candidate.json").write_text(json.dumps(pin, sort_keys=True, indent=2) + "\n")
        probe = target / 'probe'; probe.mkdir(mode=0o700)
        (probe / 'candidate.json').write_text(json.dumps(pin, sort_keys=True, indent=2) + '\n')
        # HTTP probe runs on the host using the image's Python through host networking,
        # without mounting private.env or retaining credentials in its output.
        run(["docker", "run", "--rm", "--network", "host", "-v", str(probe) + ":/proof",
             "--entrypoint", "/app/.venv/bin/python", images["backend"], "/app/scripts/chat_candidate_acceptance.py", "collect-http",
             "--candidate", "/proof/candidate.json", "--ledger", "/proof/http-observations.jsonl", "--output", "/proof/http-proof.json"])
        audit = """import asyncio,json
from sqlalchemy import text
from app.core.database import AsyncSessionLocal,async_engine
from app.core.config import settings
from app.services.chat_data_readiness import chat_data_readiness
async def main():
 assert not any((settings.gemini_api_key,settings.openai_api_key,settings.deepseek_api_key,settings.tushare_token))
 async with AsyncSessionLocal() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  result=await chat_data_readiness(db)
  await db.rollback()
 await async_engine.dispose()
 print(json.dumps(result))
asyncio.run(main())"""
        data = json.loads(run(["docker", "exec", api, "/app/.venv/bin/python", "-c", audit]).decode().strip().splitlines()[-1])
        (target / "data-readiness-proof.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
        after = public_ready()
        if before != after or inspect("aastock-mvp-backend-1")["Image"] != backend["Image"]:
            raise ValueError("PRODUCTION_BASELINE_CHANGED_DURING_PRIVATE_CHECK")
        proof.update(completed=True, images=images, candidate=pin, data_readiness=data,
                     http_preflight=json.loads((probe / "http-proof.json").read_text()),
                     runtime_files=request["runtime_files"], model_credentials_empty=True,
                     production_before=before, production_after=after,
                     g3_release_accepted=False, finished_at=datetime.now(timezone.utc).isoformat())
        return 0
    except Exception as exc:
        proof.update(completed=False, error_class=type(exc).__name__)
        raise
    finally:
        cleanup_ok = True
        for name in reversed(created):
            command = ["docker", "network", "rm", name[8:]] if name.startswith("network:") else ["docker", "rm", "-f", name]
            cleanup_ok = subprocess.run(command, stdout=log, stderr=log, timeout=30).returncode == 0 and cleanup_ok
        proof["private_containers_removed"] = cleanup_ok
        (target / "private-proof.json").write_text(json.dumps(proof, sort_keys=True, indent=2) + "\n")
        log.close()
        print(json.dumps({key: proof[key] for key in ("release_id", "commit", "production_traffic_switched", "model_calls", "provider_calls")}))


if __name__ == "__main__":
    raise SystemExit(main())
