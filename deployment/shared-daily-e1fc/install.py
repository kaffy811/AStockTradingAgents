"""Install only the already-verified, date-bounded timer. No immediate collection."""
from datetime import datetime, time, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from zoneinfo import ZoneInfo


def install():
    if os.geteuid() != 0:
        raise ValueError('EXISTING_ADMIN_REQUIRED')
    root = Path('/opt/tradingagents/collectors/shared-daily-e1fc')
    manifest = json.loads((root / 'manifest.json').read_text())
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    if now.date().isoformat() != manifest['approved_market_date'] or now.time() >= time(16, 10):
        raise ValueError('INSTALL_BEFORE_FIRST_APPROVED_SLOT_ONLY')
    if manifest['commit'] != 'e1fc419df794f4333aa3797e70214b360b22bb6e':
        raise ValueError('CANDIDATE_CHANGED')
    for name, digest in manifest['files'].items():
        if '/' in name or (root / name).is_symlink() or sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError('STAGED_FILES_CHANGED')
    checks = json.loads((root / 'state/preinstall-checks.json').read_text())
    systemd = json.loads((root / 'state/systemd-inspect-proof.json').read_text())
    if (checks['unit_verify_exit'] or checks['calendar_exit'] or checks['morning_collect_exit'] != 1
            or systemd['systemd_inspect_exit'] or systemd['worker_exit'] or systemd['read_only'] != 'on'
            or systemd['model_calls'] != 0 or systemd['provider_requests_delta']):
        raise ValueError('PREINSTALL_CHECKS_INCOMPLETE')

    def call(args):
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError('INSTALL_COMMAND_FAILED')
        return result.stdout.strip()

    def live():
        row = json.loads(call(['docker', 'inspect', 'aastock-mvp-backend-1']))[0]
        env = dict(v.split('=', 1) for v in row['Config']['Env'] if '=' in v)
        if (row['Image'] != 'sha256:cb7136c27c97ecaaaaaacac26409b74b8638206a077b1aa7dfc8cc1b44ca1e67'
                or env.get('DEPLOYMENT_RELEASE_ID') != 'chat-contract-7ce9cd9a50ca'
                or any(env.get(k, 'false').lower() not in ('false', '0', '') for k in
                       ('ENABLE_REPORT_QA', 'FULL_ANALYSIS_PAID_EXECUTION_ENABLED', 'FULL_ANALYSIS_BETA_ENABLED'))):
            raise ValueError('LIVE_BASELINE_CHANGED')
        return row['Image']

    def cron_hash(user):
        row = subprocess.run(['crontab', '-u', user, '-l'], capture_output=True, timeout=10)
        return {'exit': row.returncode, 'sha256': sha256(row.stdout).hexdigest()}

    before = {user: cron_hash(user) for user in ('root', 'admin')}
    old_image = live()
    units = ['panxiao-shared-daily-e1fc.service', 'panxiao-shared-daily-e1fc.timer']
    for name in units:
        target = Path('/etc/systemd/system') / name
        if target.exists() or target.is_symlink():
            raise ValueError('UNIT_ALREADY_EXISTS')
    for name in units:
        target = Path('/etc/systemd/system') / name
        with target.open('xb') as stream:
            stream.write((root / name).read_bytes())
        target.chmod(0o644)
    call(['systemctl', 'daemon-reload'])
    call(['systemctl', 'enable', '--now', units[1]])
    after = {user: cron_hash(user) for user in ('root', 'admin')}
    proof = {'observed_at': datetime.now(timezone.utc).isoformat(), 'commit': manifest['commit'],
             'timer_enabled': call(['systemctl', 'is-enabled', units[1]]),
             'timer_active': call(['systemctl', 'is-active', units[1]]),
             'service': call(['systemctl', 'show', units[0], '-p', 'ActiveState', '-p', 'ExecMainStartTimestamp', '-p', 'Result']),
             'timer_schedule': call(['systemctl', 'show', units[1], '-p', 'NextElapseUSecRealtime', '-p', 'TimersCalendar', '-p', 'Persistent']),
             'cron_before': before, 'cron_after': after, 'cron_unchanged': before == after,
             'production_image_unchanged': old_image == live(), 'traffic_switched': False,
             'provider_calls_during_install': 0, 'model_calls_during_install': 0,
             'job_manifest_sha256': sha256((root / 'manifest.json').read_bytes()).hexdigest(),
             'g3_accepted': False}
    assert proof['timer_enabled'] == 'enabled' and proof['timer_active'] == 'active' and proof['cron_unchanged']
    assert 'ActiveState=inactive' in proof['service'] and 'ExecMainStartTimestamp=\n' in proof['service'] + '\n'
    with (root / 'state/install-proof.json').open('x') as stream:
        os.chmod(stream.name, 0o600)
        json.dump(proof, stream, sort_keys=True, indent=2)
    print(json.dumps(proof, sort_keys=True, indent=2))


if __name__ == '__main__':
    install()
