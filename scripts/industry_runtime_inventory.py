"""Read-only, secret-minimizing producer inventory. Run on one authorized host.

Never prints env values, argv, cron commands, connection strings or key hashes.
Credential tags use a fresh in-memory HMAC key and are comparable ONLY within
this snapshot; different tokens do not prove different supplier accounts.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import platform
import re
import subprocess
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

FILES = (
    "app/datasource/tushare_http.py",
    "app/datasource/tushare_client.py",
    "app/datasource/industry_source_client.py",
    "app/services/provider_request_budget.py",
    "scripts/collect_industry_v2.py",
    "scripts/provider_budget_admin.py",
)

DB_PROBE = r"""
import asyncio,json,sys,hmac,hashlib
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from app.core.config import settings
request=json.load(sys.stdin);key=bytes.fromhex(request['nonce'])
def tag(value):return hmac.new(key,value.encode(),hashlib.sha256).hexdigest() if value else None
result={'credential_present':bool(settings.tushare_token),'credential_tag':tag(settings.tushare_token or ''),
        'account_scope_present':bool(getattr(settings,'tushare_account_ref','')),
        'account_scope_tag':tag(getattr(settings,'tushare_account_ref','')),
        'flags':{name:getattr(settings,name,None) for name in ('industry_publication_read_v2_enabled',
           'industry_collection_v2_enabled','enable_report_qa','enable_report_rag')},
        'model_keys_present':{name:bool(getattr(settings,name,None)) for name in
           ('gemini_api_key','openai_api_key','deepseek_api_key','deepseek_api_key_staging')},
        'files':{name:hashlib.sha256(Path('/app',name).read_bytes()).hexdigest()
                 if Path('/app',name).is_file() else None for name in request['files']}}
async def main():
    engine=create_async_engine(settings.database_url,poolclass=NullPool,hide_parameters=True,
       connect_args={'statement_cache_size':0,'command_timeout':5})
    try:
      async with engine.connect() as db:
        await db.execute(text('SET TRANSACTION READ ONLY'))
        result['transaction_read_only']=await db.scalar(text('SHOW transaction_read_only'))=='on'
        heads=(await db.scalars(text('SELECT version_num FROM alembic_version'))).all()
        result['schema_revisions']=[str(h) if str(h).isalnum() and len(str(h))<=40 else 'invalid' for h in heads]
        identity=(await db.execute(text('SELECT current_database(),current_schema()'))).one()
        try:
          async with db.begin_nested():
            cluster=str(await db.scalar(text('SELECT system_identifier FROM pg_control_system()')))
          result['authority_identity_tag']=tag(json.dumps([cluster,*identity]))
        except Exception:result['authority_identity_tag']=None
        tables={name:bool(await db.scalar(text('SELECT to_regclass(:name)'),{'name':name}))
                for name in ('provider_credentials','provider_budget_policies','provider_requests')}
        result['budget_tables_present']=all(tables.values())
        if all(tables.values()):
          bound=await db.scalar(text('SELECT account_ref FROM provider_credentials WHERE token_hash=:key'),
                     {'key':hashlib.sha256((settings.tushare_token or '').encode()).hexdigest()})
          result['credential_bound_to_configured_scope']=bool(bound and bound==getattr(settings,'tushare_account_ref',''))
          result['active_budget_policy']=bool(await db.scalar(text('SELECT count(*) FROM provider_budget_policies WHERE account_ref=:scope AND valid_from<=clock_timestamp() AND valid_until>clock_timestamp()'),{'scope':bound or ''}))
    except Exception as exc:result['metadata_error_class']=type(exc).__name__
    finally:await engine.dispose()
asyncio.run(main());print(json.dumps(result))
"""


def tag(key: bytes, value: str) -> str | None:
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest() if value else None


def sanitized_container(obj: dict[str, Any], key: bytes) -> dict[str, Any]:
    env = dict(
        item.split("=", 1)
        for item in obj.get("Config", {}).get("Env", [])
        if "=" in item
    )
    config = obj.get("Config", {})
    labels = config.get("Labels") or {}
    state = obj.get("State", {})
    url = env.get("DATABASE_URL", "")
    try:
        parts = urlsplit(url)
        connection = [
            parts.hostname,
            parts.port,
            parts.path,
            parts.username,
            parts.query,
            env.get("PGOPTIONS", ""),
        ]
    except ValueError:
        connection = ["invalid"]
    return {
        "id": obj["Id"],
        "name": obj.get("Name", "").lstrip("/"),
        "image_id": obj.get("Image"),
        "state": state.get("Status"),
        "running": bool(state.get("Running")),
        "service": labels.get("com.docker.compose.service"),
        "revision": labels.get("org.opencontainers.image.revision"),
        "credential_present_in_env": bool(env.get("TUSHARE_TOKEN")),
        "credential_env_tag": tag(key, env.get("TUSHARE_TOKEN", "")),
        "account_scope_present_in_env": bool(env.get("TUSHARE_ACCOUNT_REF")),
        "account_scope_env_tag": tag(key, env.get("TUSHARE_ACCOUNT_REF", "")),
        "connection_descriptor_tag": tag(key, json.dumps(connection)) if url else None,
        "file_backed_configuration_unverified": True,
        "mounts": [
            {
                "destination": m.get("Destination"),
                "type": m.get("Type"),
                "writable": bool(m.get("RW")),
            }
            for m in obj.get("Mounts", [])
        ],
        "command_tag": tag(key, json.dumps([obj.get("Path"), obj.get("Args")])),
    }


def run(args: list[str], *, stdin: str | None = None, timeout: int = 15) -> str:
    result = subprocess.run(
        args, input=stdin, capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.returncode:
        raise RuntimeError("INVENTORY_COMMAND_FAILED")
    return result.stdout


def collect(probe_db: bool = False) -> dict[str, Any]:
    key = os.urandom(32)
    containers = []
    errors = []
    identifiers = run(["docker", "ps", "-aq"]).split()
    for identifier in identifiers:
        if not re.fullmatch(r"[a-f0-9]{12,64}", identifier):
            raise ValueError("CONTAINER_ID_INVALID")
        obj = json.loads(run(["docker", "inspect", "--type", "container", identifier]))[
            0
        ]
        item = sanitized_container(obj, key)
        if (
            probe_db
            and item["running"]
            and item["service"] in ("backend", "candidate-api", "worker", "collector")
        ):
            try:
                output = run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        identifier,
                        "/app/.venv/bin/python",
                        "-B",
                        "-c",
                        DB_PROBE,
                    ],
                    stdin=json.dumps({"nonce": key.hex(), "files": FILES}),
                    timeout=25,
                )
                item["application"] = json.loads(output.splitlines()[-1])
            except Exception as exc:
                item["application_probe_error"] = type(exc).__name__
        containers.append(item)
    timers = []
    try:
        units = run(["systemctl", "list-timers", "--all", "--no-legend", "--plain"])
        names = sorted(
            {
                w
                for w in units.split()
                if re.fullmatch(r"[A-Za-z0-9_.@:-]+\.timer", w)
                and any(p in w.lower() for p in ("panxiao", "trading", "tushare"))
            }
        )
        for name in names:
            values = run(
                [
                    "systemctl",
                    "show",
                    name,
                    "-p",
                    "ActiveState",
                    "-p",
                    "SubState",
                    "-p",
                    "LastTriggerUSec",
                    "-p",
                    "NextElapseUSecRealtime",
                ]
            )
            timers.append(
                {
                    "unit": name,
                    "state": dict(
                        line.split("=", 1)
                        for line in values.splitlines()
                        if "=" in line
                    ),
                }
            )
    except Exception:
        errors.append("SYSTEMD_SCOPE_UNAVAILABLE")
    cron = []
    try:
        for line in run(["crontab", "-l"]).splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                cron.append(
                    {
                        "command_tag": tag(key, line),
                        "project_match": bool(
                            re.search("panxiao|trading|tushare", line, re.I)
                        ),
                    }
                )
    except Exception:
        errors.append("CURRENT_USER_CRON_UNAVAILABLE")
    possible = []
    try:
        for line in run(["ps", "-eo", "pid=,ppid=,comm="]).splitlines():
            parts = line.split(maxsplit=2)
            if len(parts) == 3 and any(
                x in parts[2].lower() for x in ("python", "uvicorn", "tushare")
            ):
                possible.append(
                    {
                        "pid": int(parts[0]),
                        "ppid": int(parts[1]),
                        "executable": parts[2].rsplit("/", 1)[-1],
                        "supplier_use_verified": False,
                    }
                )
    except Exception:
        errors.append("PROCESS_SCOPE_UNAVAILABLE")
    return {
        "version": 1,
        "snapshot_id": str(uuid4()),
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "host_tag": tag(key, platform.node()),
        "platform": platform.system(),
        "architecture": platform.machine(),
        "tag_scope": "this_snapshot_only",
        "containers": containers,
        "project_timers": timers,
        "current_user_cron": cron,
        "possible_processes": possible,
        "unknowns": errors,
        "coverage": "one_host_docker_and_process_metadata_current_user_cron_only",
        "global_account_coverage_confirmed": False,
        "provider_calls": 0,
        "paid_model_calls": 0,
        "configuration_changes": False,
    }


def save_private(path, payload: dict[str, Any]) -> None:
    from pathlib import Path
    import stat

    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("PRIVATE_OUTPUT_SYMLINK_FORBIDDEN")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if (
        path.parent.stat().st_uid != os.getuid()
        or stat.S_IMODE(path.parent.stat().st_mode) & 0o077
    ):
        raise ValueError("PRIVATE_OUTPUT_DIRECTORY_REQUIRED")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", closefd=False) as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(fd)
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-db", action="store_true")
    parser.add_argument("--private-output")
    args = parser.parse_args()
    if not args.private_output:
        parser.error("PRIVATE_SERVER_OUTPUT_REQUIRED")
    report = collect(args.probe_db)
    if args.private_output:
        save_private(args.private_output, report)
        print(
            json.dumps(
                {
                    "saved_on_server": True,
                    "path": args.private_output,
                    "business_rows_read": 0,
                    "provider_calls": 0,
                    "configuration_changes": False,
                }
            )
        )
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
