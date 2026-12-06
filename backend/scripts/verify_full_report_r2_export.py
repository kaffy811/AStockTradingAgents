"""Offline byte/hash verifier only. Does not execute any exported source or PDF."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from typing import Any


def verify(root: Path) -> dict[str, Any]:
    root = root.absolute()
    if root.resolve() != root:
        raise ValueError('EXPORT_ROOT_SYMLINK')
    if (root/'manifest.json').resolve() != root/'manifest.json':
        raise ValueError('EXPORT_MANIFEST_SYMLINK')
    manifest = json.loads((root/'manifest.json').read_text())
    if manifest.get('state') != 'complete' or manifest.get('version') != 'full-report-r2-evidence-v1':
        raise ValueError('EXPORT_NOT_COMPLETE')
    seen = set()
    for record in manifest['files']:
        relative = PurePosixPath(record['path'])
        if relative.is_absolute() or '..' in relative.parts or str(relative) in seen:
            raise ValueError('EXPORT_UNSAFE_OR_DUPLICATE_PATH')
        seen.add(str(relative))
        target = root.joinpath(*relative.parts)
        if target.resolve() != target or not target.is_file():
            raise ValueError('EXPORT_FILE_NOT_REGULAR')
        if not 0 <= record['bytes'] <= 100*1024*1024 or target.stat().st_size != record['bytes']:
            raise ValueError('EXPORT_FILE_RESOURCE_LIMIT')
        content = target.read_bytes()
        if len(content) != record['bytes'] or hashlib.sha256(content).hexdigest() != record['sha256']:
            raise ValueError('EXPORT_FILE_HASH_MISMATCH')
    samples = json.loads((root/'samples.json').read_text())
    if len(samples) != manifest['reports'] or sum(s['pages'] for s in samples) != manifest['pages']:
        raise ValueError('EXPORT_SAMPLE_DENOMINATOR_MISMATCH')
    for sample in samples:
        if not re.fullmatch(r'\d{6}\.(?:SH|SZ|BJ)-20\d{2}-(?:annual|semi_annual|q1|q3)',sample['sample_id']):
            raise ValueError('EXPORT_SAMPLE_PATH_INVALID')
        prefix = root/'reports'/sample['sample_id']
        if any(f'reports/{sample["sample_id"]}/{name}' not in seen for name in ('original.pdf','binding-and-status.json')):
            raise ValueError('EXPORT_UNLISTED_SAMPLE_FILE')
        if hashlib.sha256((prefix/'original.pdf').read_bytes()).hexdigest() != sample['pdf_sha256']:
            raise ValueError('EXPORT_ORIGINAL_HASH_MISMATCH')
        binding = json.loads((prefix/'binding-and-status.json').read_text())
        for row in binding['page_artifacts']:
            if (type(row['page']) is not int or row['page'] < 1
                    or f'reports/{sample["sample_id"]}/pages/{row["page"]}.json.gz' not in seen):
                raise ValueError('EXPORT_PAGE_PATH_INVALID')
            # Read only our bounded JSON artifacts; no pickles/macros/code.
            with gzip.open(prefix/'pages'/f"{row['page']}.json.gz", 'rb') as source:
                content = source.read(4*1024*1024+1)
            if len(content)>4*1024*1024:
                raise ValueError('EXPORT_PAGE_RESOURCE_LIMIT')
            page = json.loads(content)
            digest = hashlib.sha256(json.dumps(page,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            if digest != row['artifact_sha256'] or digest != row['exported_page_digest']:
                raise ValueError('EXPORT_PAGE_DIGEST_MISMATCH')
    return {'reports':len(samples),'pages':manifest['pages'],'files_checked':len(seen),
            'processor_sha256':manifest['processor_sha256'],'hashes_verified':True,
            'financial_accuracy_verified':False,'professional_approval':False,'model_calls':0}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    args=parser.parse_args()
    try:
        print(json.dumps(verify(args.root),ensure_ascii=False,indent=2))
    except (ValueError,KeyError,OSError) as exc:
        raise SystemExit(type(exc).__name__ + ': evidence verification failed') from None
