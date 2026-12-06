"""Source inventory safeguards; all rows/files below are explicitly synthetic."""
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from tests.test_ai_engine_v2_postgres import database

SPEC = importlib.util.spec_from_file_location(
    'v2_source_inventory', Path(__file__).resolve().parents[2] / 'scripts/ai_v2_source_inventory.py',
)
inventory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory)


def test_archive_inventory_hashes_only_named_records_without_returning_bodies(tmp_path):
    root = tmp_path / 'archive'
    root.mkdir(mode=0o700)
    raw = b'synthetic source response, not vendor evidence'
    path = root / ('raw-' + hashlib.sha256(raw).hexdigest())
    path.write_bytes(raw)
    path.chmod(0o600)
    (root / 'signing-key').write_text('synthetic secret must not be inspected')
    result = inventory.archive_inventory(root)
    assert result['counts'] == {'raw': 1}
    assert result['files'][0]['digest_matches'] is True
    assert 'synthetic' not in json.dumps(result)
    assert result['signature_and_request_bindings_verified'] is False


def test_archive_symlinks_and_missing_history_are_not_recreated(tmp_path):
    missing = tmp_path / 'missing'
    assert inventory.archive_inventory(missing)['status'] == 'ARCHIVE_NOT_FOUND'
    assert not missing.exists()
    linked = tmp_path / 'linked'
    linked.symlink_to(tmp_path, target_is_directory=True)
    assert inventory.archive_inventory(linked)['status'] == 'SYMLINK_OR_RELATIVE_ROOT_REJECTED'


def test_private_materials_are_append_only_and_not_world_readable(tmp_path):
    root = tmp_path / 'private'
    first = inventory.save_private(root, {'sample': 'one'})
    second = inventory.save_private(root, {'sample': 'two'})
    assert first != second and json.loads(first.read_text()) == {'sample': 'one'}
    assert first.stat().st_mode & 0o077 == 0
    assert root.stat().st_mode & 0o077 == 0
    root.chmod(0o755)
    with pytest.raises(ValueError, match='PRIVATE_OUTPUT_ROOT_REQUIRED'):
        inventory.save_private(root, {})


def test_container_argument_cannot_be_shell_or_option_injection():
    with pytest.raises(ValueError, match='CONTAINER_ID_INVALID'):
        inventory.collect('--privileged; print-secret', [])


def test_inventory_uses_existing_container_environment_and_never_admits_sources(monkeypatch):
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=json.dumps({
            'read_only': True, 'master_rows': [], 'columns': [],
            'reason': 'MASTER_SCHEMA_INCOMPLETE',
        }))
    monkeypatch.setattr(inventory.subprocess, 'run', run)
    result = inventory.collect('synthetic-api', [])
    assert calls[0][:6] == ['docker', 'exec', '-i', 'synthetic-api', '/app/.venv/bin/python', '-c']
    assert result['entitlement_verified'] is False
    assert result['production_profile_approved'] is False
    assert result['master']['reason'] == 'MASTER_SCHEMA_INCOMPLETE'


async def test_stock_master_probe_uses_real_read_only_isolated_database(database):
    sessions = database[0]
    async with sessions.begin() as db:
        await db.execute(text('''CREATE TABLE stock_master(market text,symbol text,name text,
            exchange text,asset_type text,status text,source text,updated_at timestamptz)'''))
        await db.execute(text("""INSERT INTO stock_master VALUES
            ('CN','300166','合成样本','SZSE','stock','active','synthetic',clock_timestamp()),
            ('US','TEST','Excluded','TEST','stock','active','synthetic',clock_timestamp())"""))
    try:
        url = sessions.kw['bind'].url.render_as_string(hide_password=False)
        # A child process injects only this test DB setting; no app config,
        # provider credential or production engine is imported by the probe.
        code = ('import sys,types\n'
                f'sys.modules["app.core.config"]=types.SimpleNamespace(settings=types.SimpleNamespace(database_url={url!r}))\n'
                + inventory.DB_PROBE)
        result = await asyncio.to_thread(
            subprocess.run, [sys.executable, '-c', code], capture_output=True,
            text=True, timeout=15, env={**os.environ, 'GEMINI_API_KEY':'', 'TUSHARE_TOKEN':''},
        )
        assert result.returncode == 0
        data = json.loads(result.stdout)
        assert data['read_only'] is True
        assert len(data['master_rows']) == 1
        assert data['master_rows'][0]['symbol'] == '300166'
        assert 'list_date' not in data['columns']
    finally:
        async with sessions.begin() as db:
            await db.execute(text('DROP TABLE stock_master'))


READINESS_SPEC = importlib.util.spec_from_file_location(
    'v2_source_readiness', Path(__file__).resolve().parents[2] / 'scripts/ai_v2_source_readiness.py',
)
readiness = importlib.util.module_from_spec(READINESS_SPEC)
READINESS_SPEC.loader.exec_module(readiness)


def test_readiness_extracts_only_source_paths_never_cron_secrets():
    command = "TOKEN=fixture-secret python collect_industry_v2.py --archive '/private/source archive' --manifest /private/manifest.json --token hidden"
    assert readiness.job_paths(command) == ['/private/manifest.json', '/private/source archive']
    assert 'fixture-secret' not in json.dumps(readiness.job_paths(command))


def test_readiness_rejects_container_option_injection_before_running(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('must not start subprocess')
    monkeypatch.setattr(readiness, 'run', forbidden)
    with pytest.raises(ValueError, match='CONTAINER_INVALID'):
        readiness.collect('--privileged')
