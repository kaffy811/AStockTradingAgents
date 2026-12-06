"""Host-side bounded data job. Does not edit application, proxy, roles or schema."""
import argparse
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from uuid import uuid4

from worker import assert_window

COMMIT = 'd425e0a80144f17f86c8e4321128b00936641938'
IMAGE = 'sha256:6b8c07ab2fd7b087cae2f7ff1e6b190efad726e20bf39cbf6e05da2bdb114214'
PREVIOUS_IMAGE = 'sha256:079b62e4f0a32b5f2e60a20f3b603348ac2787db90b68ed85b9ab99a238e61b7'
BASE_IMAGE = 'sha256:cb7136c27c97ecaaaaaacac26409b74b8638206a077b1aa7dfc8cc1b44ca1e67'
REPAIR_IMAGE = 'sha256:180bd3756456e049daf0d6f5126227cffa7caab997250a6f8883f0f7bdb83b52'
REPAIR_RELEASE = 'chat-g23-dfaf160b132e'
SUGGESTIONS_RELEASE = 'chat-g23-d425e0a80144'
BASELINES = {(BASE_IMAGE, 'chat-contract-7ce9cd9a50ca'), (PREVIOUS_IMAGE, 'chat-g23-e1fc419df794'), (REPAIR_IMAGE, REPAIR_RELEASE), (IMAGE, SUGGESTIONS_RELEASE)}
NETWORK = 'tradingagents-p125-staging_net'
OFF = ('ENABLE_CREATE_ALL', 'ENABLE_REPORT_QA', 'ENABLE_REPORT_RAG', 'FULL_ANALYSIS_BETA_ENABLED',
       'FULL_ANALYSIS_USER_ENABLED', 'FULL_ANALYSIS_USER_OPEN_ENROLLMENT', 'FULL_ANALYSIS_PAID_EXECUTION_ENABLED',
       'COMPANY_V2_FINANCIAL_FUSION_ENABLED', 'COMPANY_V2_FINANCIAL_FUSION_AUTO_RUN',
       'COMPANY_V2_FINANCIAL_FUSION_WORKER_ENABLED', 'COMPANY_V2_FINANCIAL_FUSION_STAGE3_AUTHORIZED',
       'PI_AGENT_SHADOW_ENABLED')


def job_environment(live, image_env, action):
    if not live.get('DATABASE_URL') or action == 'collect' and not live.get('TUSHARE_TOKEN'):
        raise ValueError('REQUIRED_DATA_CONFIGURATION_MISSING')
    env = {key: '' for key in set(live) | set(image_env)
           if key.endswith(('_API_KEY', '_TOKEN', '_SECRET'))}
    env.update({key: 'false' for key in OFF})
    env.update(DATABASE_URL=live['DATABASE_URL'], TUSHARE_TOKEN=live.get('TUSHARE_TOKEN', '') if action == 'collect' else '',
               SECRET_KEY=secrets.token_hex(32), APP_ENV='staging', REDIS_URL='redis://127.0.0.1:1',
               PYTHONDONTWRITEBYTECODE='1', DEPLOYMENT_RELEASE_ID=SUGGESTIONS_RELEASE,
               GIT_SHA=COMMIT, DYNAMIC_ENGLISH_MODE='off', EMBEDDING_PROVIDER='mock',
               GEMINI_API_KEY='', DEEPSEEK_API_KEY='', OPENAI_API_KEY='', DEEPSEEK_API_KEY_STAGING='',
               BROKER_POLICY_CORPUS_PATH='', FULL_ANALYSIS_PHASE_TOKEN_CAP='10000000')
    if any('\n' in value or '\r' in value for value in env.values()):
        raise ValueError('MULTILINE_CONFIGURATION_REFUSED')
    return env


def inspect(name):
    return json.loads(subprocess.check_output(['docker', 'inspect', name], stderr=subprocess.DEVNULL, timeout=15))[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('inspect', 'collect'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / 'manifest.json').read_text())
    if manifest['commit'] != COMMIT or manifest['image'] != IMAGE:
        raise ValueError('MANIFEST_IDENTITY_MISMATCH')
    for name in ('run.py', 'worker.py'):
        if (root / name).is_symlink() or sha256((root / name).read_bytes()).hexdigest() != manifest['files'][name]:
            raise ValueError('JOB_FILE_HASH_MISMATCH')
    if args.action == 'collect':
        assert_window(manifest['approved_market_date'], datetime.now(timezone.utc))
    if os.geteuid() != 0:
        raise ValueError('EXISTING_ADMIN_REQUIRED')
    state = root / 'state'
    state.mkdir(mode=0o700, exist_ok=True)
    if state.is_symlink() or state.stat().st_mode & 0o077:
        raise ValueError('PRIVATE_STATE_DIRECTORY_REQUIRED')
    lock_fd = os.open(state / 'run.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock_fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        live = inspect('aastock-mvp-backend-1')
        env = dict(row.split('=', 1) for row in live['Config']['Env'] if '=' in row)
        if (live['Image'], env.get('DEPLOYMENT_RELEASE_ID')) not in BASELINES:
            raise ValueError('LIVE_BASELINE_CHANGED')
        if any(env.get(key, 'false').lower() not in ('false', '0', '') for key in ('ENABLE_REPORT_QA', 'FULL_ANALYSIS_PAID_EXECUTION_ENABLED', 'FULL_ANALYSIS_BETA_ENABLED')):
            raise ValueError('LIVE_GENERATION_NOT_CLOSED')
        image = inspect(IMAGE)
        if image['Id'] != IMAGE or image['Config'].get('Labels', {}).get('org.opencontainers.image.revision') != COMMIT:
            raise ValueError('FIXED_IMAGE_MISMATCH')
        if NETWORK not in live['NetworkSettings']['Networks']:
            raise ValueError('DEPENDENCY_NETWORK_CHANGED')
        image_env = dict(row.split('=', 1) for row in image['Config'].get('Env') or [] if '=' in row)
        jobenv = job_environment(env, image_env, args.action)
        name = 'panxiao-shared-daily-' + uuid4().hex[:12]
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        with tempfile.NamedTemporaryFile(mode='w', dir=state, prefix='env-', delete=True) as config:
            config.write(''.join(key + '=' + value + '\n' for key, value in jobenv.items()))
            config.flush()
            command = ['docker', 'run', '--rm', '--pull=never', '--name', name, '--network', NETWORK,
                       '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--log-driver=none',
                       '--memory=1g', '--cpus=1', '--pids-limit=128', '--tmpfs', '/tmp:rw,nosuid,noexec,size=64m',
                       '--env-file', config.name, '-v', str(root / 'worker.py') + ':/controlled/worker.py:ro',
                       '--entrypoint', '/app/.venv/bin/python', IMAGE, '/controlled/worker.py',
                       args.action, manifest['approved_market_date']]
            try:
                result = subprocess.run(command, capture_output=True, timeout=720)
            finally:
                subprocess.run(['docker', 'rm', '-f', name], capture_output=True, timeout=30)
        # Raw output stays private on the server; public stdout contains only the bounded proof.
        raw_path = state / (stamp + '.private.log')
        with raw_path.open('xb') as stream:
            os.chmod(raw_path, 0o600)
            stream.write(result.stdout + result.stderr)
        lines = result.stdout.decode(errors='replace').splitlines()
        rows = [line[len('SHARED_DAILY_PROOF='):] for line in lines if line.startswith('SHARED_DAILY_PROOF=')]
        proof = {'commit': COMMIT, 'image': IMAGE, 'action': args.action, 'exit_code': result.returncode,
                 'observed_at': datetime.now(timezone.utc).isoformat(), 'raw_output_sha256': sha256(result.stdout + result.stderr).hexdigest(),
                 'job_manifest_sha256': sha256((root / 'manifest.json').read_bytes()).hexdigest(),
                 'worker': json.loads(rows[-1]) if rows else None, 'traffic_switched': False}
        with (state / (stamp + '.json')).open('x') as stream:
            os.chmod(stream.name, 0o600)
            json.dump(proof, stream, sort_keys=True, indent=2)
        if inspect('aastock-mvp-backend-1')['Image'] != live['Image']:
            raise ValueError('LIVE_BASELINE_CHANGED_DURING_JOB')
        print(json.dumps(proof, sort_keys=True))
        return result.returncode if rows else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'job_failed': True, 'error_class': type(exc).__name__}))
        raise SystemExit(1)
