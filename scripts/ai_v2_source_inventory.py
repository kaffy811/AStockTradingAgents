"""Server-only read inventory: public stock master and existing source artifacts.

Database reads are read-only/repeatable-read, no SDK/provider calls. Full master
rows and filesystem findings stay in a new private server file. stdout is only
an allowlisted receipt. This is discovery, never a supplier-entitlement permit.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import Any
from uuid import uuid4

DB_PROBE = r'''
import asyncio,json
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool
from app.core.config import settings
async def main():
 engine=create_async_engine(settings.database_url,poolclass=NullPool,echo=False,
    hide_parameters=True,connect_args={'command_timeout':5,'statement_cache_size':0})
 try:
  async with engine.connect() as db:
   await db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
   await db.execute(text("SET LOCAL statement_timeout='5s'"))
   columns=(await db.scalars(text("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name='stock_master' ORDER BY ordinal_position"))).all()
   required={'market','symbol','name','exchange','asset_type','status','source','updated_at'}
   result={'columns':columns,'read_only':await db.scalar(text('SHOW transaction_read_only'))=='on','master_rows':[]}
   if required <= set(columns):
    rows=(await db.execute(text("SELECT market,symbol,name,exchange,asset_type,status,source,updated_at FROM public.stock_master WHERE market='CN' AND asset_type='stock' ORDER BY symbol LIMIT 10001"))).mappings().all()
    if len(rows)>10000:raise ValueError('MASTER_ROW_LIMIT')
    result['master_rows']=[dict(row) for row in rows]
   else:result['reason']='MASTER_SCHEMA_INCOMPLETE'
   print(json.dumps(result,ensure_ascii=False,default=str,allow_nan=False))
 finally:await engine.dispose()
try:asyncio.run(main())
except Exception:print(json.dumps({'error':'READ_ONLY_MASTER_INSPECTION_FAILED'}));raise SystemExit(1)
'''


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode()


def archive_inventory(root: Path) -> dict[str, Any]:
    """No recursive key/config scan, no source body/receipt content returned."""
    result: dict[str, Any] = {'path': str(root), 'files': [], 'truncated': False}
    if not root.is_absolute() or any(p.is_symlink() for p in (root, *root.parents)):
        return {**result, 'status': 'SYMLINK_OR_RELATIVE_ROOT_REJECTED'}
    if not root.is_dir():
        return {**result, 'status': 'ARCHIVE_NOT_FOUND'}
    counts: Counter[str] = Counter()
    # PrivateSourceArchive stores flat raw-/receipt-/bundle-<sha256> files.
    with os.scandir(root) as entries:
        for index, entry in enumerate(entries):
            if index >= 20000:
                result['truncated'] = True
                break
            match = re.fullmatch(r'(raw|receipt|bundle)-([a-f0-9]{64})', entry.name)
            if not match:
                continue
            counts[match[1]] += 1
            info = entry.stat(follow_symlinks=False)
            item = {'name': entry.name, 'size': info.st_size, 'digest_matches': False}
            if (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and info.st_uid == os.getuid() and not info.st_mode & 0o077
                    and info.st_size <= 8 * 1024 * 1024):
                fd = os.open(entry.path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    raw = os.read(fd, 8 * 1024 * 1024 + 1)
                    item['digest_matches'] = hashlib.sha256(raw).hexdigest() == match[2]
                finally:
                    os.close(fd)
            result['files'].append(item)
    return {**result, 'status': 'INSPECTED_NOT_ADMITTED', 'counts': dict(counts),
            'signature_and_request_bindings_verified': False}


def save_private(root: Path, document: dict[str, Any]) -> Path:
    if not root.is_absolute() or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError('PRIVATE_OUTPUT_ROOT_REQUIRED')
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = root.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('PRIVATE_OUTPUT_ROOT_REQUIRED')
    target = root / f'inventory-{uuid4().hex}.json'
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(canonical(document))
    return target


def collect(container: str, roots: list[Path]) -> dict[str, Any]:
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', container):
        raise ValueError('CONTAINER_ID_INVALID')
    run = subprocess.run(['docker', 'exec', '-i', container, '/app/.venv/bin/python', '-c', DB_PROBE],
                         capture_output=True, text=True, timeout=30, check=False)
    if run.returncode:
        raise ValueError('READ_ONLY_MASTER_INSPECTION_FAILED')
    master = json.loads(run.stdout)
    if master.get('read_only') is not True or 'error' in master:
        raise ValueError('READ_ONLY_MASTER_INSPECTION_FAILED')
    rows = master['master_rows']
    return {
        'observed_at': datetime.now(timezone.utc).isoformat(),
        'container': container, 'master': master,
        'master_projection_sha256': hashlib.sha256(canonical(rows)).hexdigest(),
        'master_row_count': len(rows),
        'blank_exchange_count': sum(not row.get('exchange') for row in rows),
        'archives': [archive_inventory(root) for root in roots],
        'entitlement_verified': False, 'production_profile_approved': False,
        'historical_source_responses_recreated': False,
        'admission_blockers': ['SUPPLIER_ACCOUNT_SCOPE_AND_TERMS_UNVERIFIED',
            'SOURCE_REVISION_AND_DISCLOSURE_LINEAGE_UNVERIFIED',
            'LISTING_DATES_NOT_IN_CURRENT_MASTER_SCHEMA',
            'ARCHIVE_SIGNATURE_REQUEST_AND_COMPLETENESS_REVIEW_REQUIRED'],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--container', required=True)
    parser.add_argument('--archive-root', action='append', type=Path, default=[])
    parser.add_argument('--output-root', type=Path,
                        default=Path('/var/lib/tradingagents-acceptance/ai-v2-source-inventory'))
    args = parser.parse_args()
    try:
        document = collect(args.container, args.archive_root)
        target = save_private(args.output_root, document)
        print(json.dumps({'saved_on_server': True, 'path': str(target),
            'master_row_count': document['master_row_count'],
            'blank_exchange_count': document['blank_exchange_count'],
            'master_projection_sha256': document['master_projection_sha256'],
            'archive_roots_inspected': len(document['archives']),
            'entitlement_verified': False, 'provider_calls': 0}, ensure_ascii=False))
    except Exception:
        # Never echo subprocess output, DB URLs, configuration or source bodies.
        print(json.dumps({'saved_on_server': False, 'error': 'SOURCE_INVENTORY_FAILED'}))
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
