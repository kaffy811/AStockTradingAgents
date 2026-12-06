"""Fixed FRONTEND-ONLY release. Never rebuilds/restarts/configures the backend."""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import time
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

BACKEND = 'aastock-mvp-backend-1'
FRONTEND = 'aastock-mvp-frontend-1'
BACKEND_IMAGE = 'sha256:6b8c07ab2fd7b087cae2f7ff1e6b190efad726e20bf39cbf6e05da2bdb114214'
BACKEND_RELEASE = 'chat-g23-d425e0a80144'
BACKEND_COMMIT = 'd425e0a80144f17f86c8e4321128b00936641938'
BASE_FRONT = 'sha256:314d21053f4de0d0fbde2de3c76c41a8b7d5d769503771cebd118179326c3068'
BASE_INDEX = '238a8f574aa588043be68f6ccdfb4faf8680c64d378429577b3babef27376b9a'
SCHEMA = 'h2c3d4e5f6g7'
JOB = Path('/opt/tradingagents/collectors/shared-daily-e1fc')
JOB_HASH = '15106dd51e548e858fb7d0b0fc316a9276a49beb5c104480f8067a7a69b6f23a'
OFF = ('ENABLE_REPORT_QA', 'ENABLE_REPORT_RAG', 'FULL_ANALYSIS_BETA_ENABLED',
       'FULL_ANALYSIS_USER_ENABLED', 'FULL_ANALYSIS_USER_OPEN_ENROLLMENT',
       'FULL_ANALYSIS_PAID_EXECUTION_ENABLED', 'COMPANY_V2_FINANCIAL_FUSION_ENABLED',
       'COMPANY_V2_FINANCIAL_FUSION_AUTO_RUN', 'COMPANY_V2_FINANCIAL_FUSION_WORKER_ENABLED',
       'COMPANY_V2_FINANCIAL_FUSION_STAGE3_AUTHORIZED', 'PI_AGENT_SHADOW_ENABLED')
MODEL_KEYS = ('GEMINI_API_KEY', 'DEEPSEEK_API_KEY', 'OPENAI_API_KEY',
              'DEEPSEEK_API_KEY_STAGING', 'GOOGLE_API_KEY')


def private_proxy(original: str) -> str:
    """Route only the web frontend; direct API/SSE keeps its existing upstream."""
    updated, count = re.subn(r'((?:127\.0\.0\.1|localhost):)18080\b',
                            lambda m: m[1] + '18580', original)
    if not count:
        raise ValueError('FRONTEND_UPSTREAM_NOT_RECOGNIZED')
    return updated


def frontend_command(compose: list[str], overlay: Path) -> list[str]:
    return compose + ['-f', str(overlay), 'up', '-d', '--no-deps', '--no-build',
                      '--pull', 'never', 'frontend']


def backend_snapshot(container: dict[str, Any]) -> dict[str, Any]:
    env = dict(row.split('=', 1) for row in container['Config']['Env'] if '=' in row)
    if (container['Image'] != BACKEND_IMAGE or env.get('DEPLOYMENT_RELEASE_ID') != BACKEND_RELEASE
            or any(env.get(key, '').lower() not in ('false', '0', '') for key in OFF)
            or any(env.get(key) for key in MODEL_KEYS)
            or env.get('FULL_ANALYSIS_PHASE_TOKEN_CAP') != '10000000'):
        raise ValueError('BACKEND_IDENTITY_OR_PAUSE_CHANGED')
    # Only the aggregate digest leaves this function; never export raw Env.
    return {'id': container['Id'], 'image': container['Image'],
            'started_at': container['State']['StartedAt'], 'release_id': BACKEND_RELEASE,
            'environment_sha256': sha256(json.dumps(sorted(container['Config']['Env'])).encode()).hexdigest(),
            'report_and_generation_closed': True, 'model_credentials_empty': True,
            'phase_token_cap': 10000000}


def append_assets(source: Path, shared: Path, expected: dict[str, str]) -> int:
    for name, checksum in expected.items():
        if not name.startswith('assets/'):
            continue
        rel = Path(name).relative_to('assets')
        if rel.is_absolute() or '..' in rel.parts:
            raise ValueError('ASSET_PATH_INVALID')
        src, dst = source / name, shared / rel
        if not src.is_file() or src.is_symlink() or dst.is_symlink() or sha256(src.read_bytes()).hexdigest() != checksum:
            raise ValueError('ASSET_SOURCE_INVALID')
        if dst.exists():
            if sha256(dst.read_bytes()).hexdigest() != checksum:
                raise ValueError('EXISTING_ASSET_COLLISION')
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with dst.open('xb') as stream:
                stream.write(src.read_bytes())
            dst.chmod(0o644)
    return sum(name.startswith('assets/') for name in expected)


def observe_public(get: Callable[[str, str], tuple[int, bytes]]) -> dict[str, Any]:
    """Always used in finally, including when rollback commands raise."""
    try:
        code, body = get('https://aastock.cloud', '/api/v1/health/ready?probe=' + uuid4().hex)
        ready = json.loads(body)
        page_code, page = get('https://aastock.cloud', '/')
        return {'status': code, 'backend_release_id': ready.get('release_id'),
                'schema_version': ready.get('schema_version'), 'ready': ready.get('status'),
                'report_qa_enabled': ready.get('report_qa_enabled'),
                'index_status': page_code, 'index_sha256': sha256(page).hexdigest()}
    except Exception as exc:
        return {'observation_failed': True, 'error_class': type(exc).__name__}


def main() -> None:
    if os.geteuid() != 0:
        raise ValueError('EXISTING_ADMIN_REQUIRED')
    package = Path(__file__).resolve().parent
    request = json.loads((package / 'request.json').read_text())
    commit = request['frontend_commit']
    if not re.fullmatch(r'[a-f0-9]{40}', commit) or request['backend_commit'] != BACKEND_COMMIT:
        raise ValueError('FIXED_MIXED_RELEASE_REQUIRED')
    try:
        fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_NOFOLLOW)
    except FileNotFoundError:
        fd = os.open('/tmp/aastock-mvp-deploy.lock', os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError('REGULAR_LOCK_REQUIRED')
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release = 'chat-ui-' + commit[:12]
        target = Path('/opt/tradingagents/releases') / release
        target.mkdir(mode=0o700, exist_ok=True)
        if target.is_symlink() or target.stat().st_mode & 0o077:
            raise ValueError('PRIVATE_RELEASE_DIRECTORY_REQUIRED')
        work = target / ('frontend-cutover-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        work.mkdir(mode=0o700)
        log = (work / 'private.log').open('xb')
        proof: dict[str, Any] = {'frontend_commit': commit, 'backend_commit': BACKEND_COMMIT,
            'frontend_release': release, 'backend_release': BACKEND_RELEASE, 'backend_rebuilt': False,
            'backend_restarted': False, 'backend_config_changed': False, 'collector_changed': False,
            'new_migrations': 0, 'model_calls': 0, 'provider_calls': 0, 'chat_posts': 0,
            'full_g3_accepted': False, 'events': []}
        name = 'panxiao-ui-' + commit[:12] + '-candidate'
        created = False
        public_changed = permanent_started = False

        def run(args: list[str], timeout: int = 180) -> bytes:
            result = subprocess.run(args, capture_output=True, timeout=timeout,
                                    env={**os.environ, 'DOCKER_BUILDKIT': '0'})
            log.write(result.stdout + result.stderr); log.flush()
            if result.returncode:
                raise RuntimeError('FRONTEND_COMMAND_FAILED')
            return result.stdout

        def inspect(identity: str) -> dict[str, Any]:
            return json.loads(subprocess.check_output(['docker', 'inspect', identity],
                stderr=subprocess.DEVNULL, timeout=15))[0]

        def save(stage: str, **details: Any) -> None:
            event = {'stage': stage, 'utc': datetime.now(timezone.utc).isoformat(), **details}
            proof['events'].append(event)
            (work / 'deployment-proof.json').write_text(json.dumps(proof, sort_keys=True, indent=2))
            print(json.dumps(event), flush=True)

        def get(origin: str, path: str) -> tuple[int, bytes]:
            try:
                with urlopen(Request(origin + path, headers={'Cache-Control': 'no-cache'}), timeout=15) as response:
                    data = response.read(5_000_001)
                    if len(data) > 5_000_000:
                        raise ValueError('HTTP_BODY_LIMIT')
                    return response.status, data
            except HTTPError as exc:
                return exc.code, exc.read(8192)

        def check(origin: str, index: str) -> None:
            status, raw = get(origin, '/api/v1/health/ready?probe=' + uuid4().hex)
            ready = json.loads(raw)
            if not (status == 200 and ready.get('status') == 'ready'
                    and ready.get('release_id') == BACKEND_RELEASE and ready.get('schema_version') == SCHEMA
                    and ready.get('report_qa_enabled') is False and ready.get('report_rag_enabled') is False):
                raise ValueError('BACKEND_READINESS_CHANGED')
            code, body = get(origin, '/')
            if code != 200 or sha256(body).hexdigest() != index:
                raise ValueError('FRONTEND_INDEX_MISMATCH')
            for path in ('/api/v1/auth/me', '/api/v1/chat/sessions', '/api/v1/chat/data-readiness'):
                if get(origin, path)[0] != 401:
                    raise ValueError('AUTHENTICATION_BOUNDARY_CHANGED')
            for path in ('/api/v1/stock/600519/report-chat/status', '/api/v1/full-reports',
                         '/api/v1/full-analysis-beta', '/api/v1/internal/full-analyses/catalog'):
                if get(origin, path)[0] != 503:
                    raise ValueError('REPORT_QUARANTINE_CHANGED')
            status, raw = get(origin, '/api/v1/research/capabilities')
            capabilities = json.loads(raw)
            if status != 200 or capabilities.get('report_qa_enabled') is not False or capabilities.get('full_report_analysis_enabled') is not False:
                raise ValueError('CAPABILITIES_CHANGED')

        def verify_assets(origin: str) -> int:
            count = 0
            for path, checksum in request['dist_files'].items():
                code, body = get(origin, '/' + path)
                if code != 200 or sha256(body).hexdigest() != checksum:
                    raise ValueError('BUILT_RESOURCE_HASH_MISMATCH')
                count += 1
            return count

        def wait_ready(port: int, index: str) -> None:
            for _ in range(40):
                try:
                    check('http://127.0.0.1:' + str(port), index)
                    return
                except Exception:
                    time.sleep(1)
            raise ValueError('FRONTEND_STRICT_READINESS_FAILED')

        def collector() -> dict[str, Any]:
            manifest_raw = (JOB / 'manifest.json').read_bytes()
            if sha256(manifest_raw).hexdigest() != JOB_HASH:
                raise ValueError('COLLECTOR_MANIFEST_CHANGED')
            manifest = json.loads(manifest_raw)
            files = {}
            for filename, checksum in manifest['files'].items():
                path = JOB / filename
                if not path.is_file() and filename.endswith(('.service', '.timer')):
                    path = Path('/etc/systemd/system') / filename
                actual = sha256(path.read_bytes()).hexdigest()
                if actual != checksum:
                    raise ValueError('COLLECTOR_FILE_CHANGED')
                files[filename] = actual
            return {'manifest_sha256': JOB_HASH, 'files': files,
                'approved_market_date': manifest['approved_market_date'],
                'scheduled_times': manifest['scheduled_times'], 'timezone': manifest['timezone'],
                'timer_state': run(['systemctl', 'is-active', 'panxiao-shared-daily-e1fc.timer']).decode().strip()}

        def budget() -> dict[str, Any]:
            code = '''import asyncio,json
from sqlalchemy import text
from app.core.database import AsyncSessionLocal,async_engine
async def main():
 async with AsyncSessionLocal() as db:
  await db.execute(text('SET TRANSACTION READ ONLY'))
  await db.execute(text("SET LOCAL statement_timeout='5s'"))
  out={'tokens':await db.scalar(text("SELECT coalesce(sum(tokens),0) FROM full_analysis_quotas WHERE bucket LIKE 'global:%'")),
       'model_records':await db.scalar(text('SELECT count(*) FROM full_analysis_model_calls')),
       'read_only':await db.scalar(text('SHOW transaction_read_only'))}
  await db.rollback()
 await async_engine.dispose()
 print(json.dumps(out))
asyncio.run(main())'''
            return json.loads(run(['docker', 'exec', BACKEND, '/app/.venv/bin/python', '-c', code]).decode().strip().splitlines()[-1])

        original = ''
        compose: list[str] = []
        fallback = work / 'rollback.json'
        try:
            backend_before = proof['backend_before'] = backend_snapshot(inspect(BACKEND))
            collector_before = proof['collector_before'] = collector()
            proof['budget_before'] = budget()
            front = inspect(FRONTEND)
            if front['Image'] != BASE_FRONT:
                raise ValueError('FRONTEND_BASELINE_CHANGED')
            check('https://aastock.cloud', BASE_INDEX)
            original = Path('/etc/caddy/Caddyfile').read_text()
            changed_proxy = private_proxy(original)
            (work / 'original-proxy.conf').write_text(original)
            context = work / 'context'; context.mkdir()
            archive_path = package / 'frontend-dist.tar.gz'
            if sha256(archive_path.read_bytes()).hexdigest() != request['archive_sha256']:
                raise ValueError('FIXED_ARCHIVE_MISMATCH')
            extracted = set()
            with tarfile.open(archive_path) as archive:
                members = archive.getmembers()
                if sum(m.size for m in members) > 50_000_000:
                    raise ValueError('ARCHIVE_LIMIT')
                for member in members:
                    path = Path(member.name)
                    if path.is_absolute() or '..' in path.parts or not (member.name == 'dist' or member.name.startswith('dist/')) or not (member.isdir() or member.isfile()):
                        raise ValueError('ARCHIVE_PATH_INVALID')
                    dst = context / path
                    if member.isdir(): dst.mkdir(parents=True, exist_ok=True)
                    else:
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        dst.write_bytes(archive.extractfile(member).read())
                        extracted.add(path.relative_to('dist').as_posix())
            if extracted != set(request['dist_files']):
                raise ValueError('ARCHIVE_FILE_SET_MISMATCH')
            for path, checksum in request['dist_files'].items():
                if not re.fullmatch(r'[A-Za-z0-9_./-]+', path) or sha256((context / 'dist' / path).read_bytes()).hexdigest() != checksum:
                    raise ValueError('BUILT_FILE_HASH_MISMATCH')
            if request['dist_files'].get('index.html') != request['index_sha256']:
                raise ValueError('INDEX_MANIFEST_MISMATCH')
            base_tag = 'panxiao-frontend:d425e0a80144'
            if inspect(base_tag)['Id'] != BASE_FRONT:
                raise ValueError('BASE_FRONTEND_TAG_CHANGED')
            recipe = context / 'Dockerfile'
            recipe.write_text('FROM ' + base_tag + '\nLABEL org.opencontainers.image.revision="' + commit + '"\nCOPY dist/ /usr/share/nginx/html/\n')
            tag = 'panxiao-frontend:' + commit[:12]
            run(['docker', 'build', '--network', 'none', '--pull=false', '-t', tag, str(context)], timeout=300)
            built = inspect(tag)
            if built['Config']['Labels']['org.opencontainers.image.revision'] != commit:
                raise ValueError('FRONTEND_REVISION_MISMATCH')
            new_image = proof['frontend_image'] = built['Id']
            manifest = {**request, 'frontend_image': new_image, 'backend_image': BACKEND_IMAGE,
                        'backend_release': BACKEND_RELEASE, 'schema': SCHEMA, 'full_g3_accepted': False}
            (work / 'manifest.json').write_text(json.dumps(manifest, sort_keys=True, indent=2))
            mount = next(m for m in front['Mounts'] if m['Destination'] == '/usr/share/nginx/html/assets' and m['Type'] == 'bind')
            shared = Path(mount['Source'])
            if not str(shared).startswith('/opt/tradingagents/release-assets-') or mount['RW']:
                raise ValueError('STATIC_ASSET_MOUNT_CHANGED')
            old_assets = {p.relative_to(shared).as_posix(): sha256(p.read_bytes()).hexdigest()
                          for p in shared.rglob('*') if p.is_file()}
            proof['old_asset_count'] = len(old_assets)
            proof['old_assets_manifest_sha256'] = sha256(json.dumps(old_assets, sort_keys=True).encode()).hexdigest()
            proof['assets_appended_or_matched'] = append_assets(context / 'dist', shared, request['dist_files'])
            if subprocess.run(['docker', 'inspect', name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                raise ValueError('CANDIDATE_ALREADY_EXISTS')
            networks = list(front['NetworkSettings']['Networks'])
            run(['docker', 'run', '-d', '--pull=never', '--restart', 'unless-stopped', '--name', name,
                 '--network', networks[0], '-p', '127.0.0.1:18580:80',
                 '-v', str(shared) + ':/usr/share/nginx/html/assets:ro', new_image])
            created = True
            for network in networks[1:]: run(['docker', 'network', 'connect', network, name])
            wait_ready(18580, request['index_sha256'])
            proof['private_resources_verified'] = verify_assets('http://127.0.0.1:18580')
            if backend_snapshot(inspect(BACKEND)) != backend_before or collector() != collector_before:
                raise ValueError('PROTECTED_BASELINE_CHANGED')
            labels = front['Config']['Labels']
            compose = ['docker', 'compose', '--env-file', labels['com.docker.compose.project.environment_file'],
                       '-p', labels['com.docker.compose.project']]
            for filename in labels['com.docker.compose.project.config_files'].split(','): compose += ['-f', filename]
            candidate = work / 'candidate.json'
            candidate.write_text(json.dumps({'services': {'frontend': {'image': new_image}}}))
            fallback.write_text(json.dumps({'services': {'frontend': {'image': BASE_FRONT}}}))

            def switch(private: bool) -> None:
                site = Path('/etc/caddy/Caddyfile')
                pending = site.with_name('Caddyfile.ui-270-pending')
                pending.write_text(changed_proxy if private else original)
                pending.chmod(site.stat().st_mode & 0o777)
                run(['caddy', 'validate', '--config', str(pending), '--adapter', 'caddyfile'])
                os.replace(pending, site)
                run(['systemctl', 'reload', 'caddy'])

            save('private_frontend_verified_backend_untouched', files=proof['private_resources_verified'])
            public_changed = True; switch(True)
            check('https://aastock.cloud', request['index_sha256'])
            save('public_new_frontend_verified')
            switch(False); check('https://aastock.cloud', BASE_INDEX)
            save('actual_return_to_old_frontend_verified')
            switch(True); check('https://aastock.cloud', request['index_sha256'])
            permanent_started = True
            run(frontend_command(compose, candidate))
            run(['docker', 'exec', FRONTEND, 'nginx', '-t'])
            run(['docker', 'exec', FRONTEND, 'nginx', '-s', 'reload'])
            wait_ready(18080, request['index_sha256'])
            switch(False); check('https://aastock.cloud', request['index_sha256'])
            proof['public_resources_verified'] = verify_assets('https://aastock.cloud')
            if inspect(FRONTEND)['Image'] != new_image:
                raise ValueError('FINAL_FRONTEND_IMAGE_MISMATCH')
            actual_front = inspect(FRONTEND)
            proof['frontend_after'] = {'id': actual_front['Id'], 'image': actual_front['Image'],
                'revision': actual_front['Config']['Labels'].get('org.opencontainers.image.revision')}
            if any(not (shared / path).is_file() or sha256((shared / path).read_bytes()).hexdigest() != checksum
                   for path, checksum in old_assets.items()):
                raise ValueError('OLD_STATIC_ASSET_CHANGED')
            proof['old_assets_preserved'] = True
            proof['backend_after'] = backend_snapshot(inspect(BACKEND))
            proof['collector_after'] = collector()
            proof['budget_after'] = budget()
            if proof['backend_after'] != backend_before or proof['collector_after'] != collector_before or proof['budget_after'] != proof['budget_before']:
                raise ValueError('BACKEND_COLLECTOR_OR_BUDGET_CHANGED')
            proof['completed'] = True
            save('frontend_live_backend_and_collector_unchanged')
        except BaseException as exc:
            proof.update(completed=False, failure_type=type(exc).__name__)
            try:
                if permanent_started:
                    run(frontend_command(compose, fallback))
                    wait_ready(18080, BASE_INDEX)
                if public_changed:
                    # Defined only after the private candidate has passed all checks.
                    switch(False)
                    check('https://aastock.cloud', BASE_INDEX)
                proof['rollback_verified' if public_changed or permanent_started else 'rollback_not_needed'] = True
            except BaseException as rollback_error:
                proof['rollback_error'] = type(rollback_error).__name__
                if created:
                    try:
                        switch(True); check('https://aastock.cloud', request['index_sha256'])
                        proof['candidate_retained_for_traffic'] = True
                    except BaseException:
                        pass
            save('frontend_release_failed', error_class=type(exc).__name__)
            raise
        finally:
            proof['public_final_observation'] = observe_public(get)
            try:
                proof['backend_final'] = backend_snapshot(inspect(BACKEND))
                proof['collector_final'] = collector()
                if ('backend_before' in proof and proof['backend_final'] != proof['backend_before']
                        or 'collector_before' in proof and proof['collector_final'] != proof['collector_before']):
                    proof.update(completed=False, unexpected_protected_change=True)
            except BaseException as exc:
                proof['final_protected_observation_failed'] = type(exc).__name__
                proof['completed'] = False
            observed = proof['public_final_observation']
            if proof.get('completed') and (observed.get('index_sha256') != request['index_sha256']
                    or observed.get('backend_release_id') != BACKEND_RELEASE or observed.get('ready') != 'ready'):
                proof.update(completed=False, final_public_verification_failed=True)
            if created and not proof.get('candidate_retained_for_traffic'):
                proof['temporary_frontend_removed'] = subprocess.run(['docker', 'rm', '-f', name],
                    stdout=log, stderr=log, timeout=30).returncode == 0
            log.close()
            (work / 'deployment-proof.json').write_text(json.dumps(proof, sort_keys=True, indent=2))
            print(json.dumps({'proof_path': str(work / 'deployment-proof.json'),
                              'completed': proof.get('completed', False)}), flush=True)


if __name__ == '__main__':
    main()
