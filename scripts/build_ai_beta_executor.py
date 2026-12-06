"""Build a new, deterministic, code-only Beta executor; never overwrite a package."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def executable_paths(root: Path = ROOT) -> list[Path]:
    fixed = ['backend/app/__init__.py', 'backend/app/services/provider_request_budget.py',
             'backend/app/services/industry_source_archive.py', 'scripts/run_ai_beta_source.py',
             'docs/implementation/ai-engine-v2/beta-executor-runtime.v1.json',
             'validation/verify_beta_executor.py', 'scripts/run_ai_beta_model_case.py']
    return sorted([*(root/'backend/app/ai_engine_v2').glob('*.py'),
                   *(root/'docs/implementation/ai-engine-v2/sql').glob('*.sql'),
                   *(root/p for p in fixed)])


def build(output: Path) -> dict:
    files = executable_paths()
    sources: dict[str, bytes] = {}
    for path in files:
        if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
            raise ValueError('EXECUTOR_SOURCE_NOT_REGULAR')
        sources[str(path.relative_to(ROOT))] = path.read_bytes()
    hashes = {path: hashlib.sha256(raw).hexdigest() for path, raw in sources.items()}
    source_hash = hashlib.sha256(canonical(hashes)).hexdigest()
    manifest = {'files': hashes, 'executor_sha256': source_hash, 'production_enabled': False}
    sources['executor-manifest.json'] = canonical(manifest) + b'\n'
    # Include only public identity extracts and the already-recorded confirmation.
    materials = ROOT/'HKNA/update_report/assets/ai-beta-r1-20261129'
    for path in (materials/'identity-evidence').glob('*.json'):
        sources['materials/identity-evidence/'+path.name] = path.read_bytes()
    sources['materials/scope.v1.json'] = (materials/'scope.v1.json').read_bytes()
    confirmation = ROOT/'HKNA/update_report/assets/ai-engine-v2-source-confirmation-20261124/user-confirmation-receipt.json'
    sources['materials/user-confirmation-receipt.json'] = confirmation.read_bytes()
    with output.open('xb') as stream, gzip.GzipFile(fileobj=stream, mode='wb', mtime=0, filename='') as gz:
        with tarfile.open(fileobj=gz, mode='w') as archive:
            for name, raw in sorted(sources.items()):
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(raw), 0o600, 0
                info.uid = info.gid = 0
                archive.addfile(info, io.BytesIO(raw))
    result = {'executor_sha256': source_hash, 'package_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
              'execution_file_count': len(hashes), 'archive_member_count': len(sources),
              'bytes': output.stat().st_size, 'production_approved': False}
    with output.with_suffix('.receipt.json').open('x') as stream:
        json.dump(result, stream, indent=2); stream.write('\n')
    with output.with_suffix('.manifest.json').open('x') as stream:
        json.dump(manifest, stream, indent=2); stream.write('\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.output)))
