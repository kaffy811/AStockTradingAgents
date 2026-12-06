"""Offline checks for the new cutover transformations; never starts deployment."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import stat

spec = importlib.util.spec_from_file_location('fixed_cutover', Path(__file__).with_name('deploy.py'))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


class CutoverTests(unittest.TestCase):
    def test_final_observation_reads_actual_release_and_page(self):
        import json
        from hashlib import sha256
        getter = unittest.mock.Mock(side_effect=[
            (200, json.dumps({'release_id': 'observed-old', 'schema_version': 'h2c3d4e5f6g7',
                              'status': 'ready', 'report_qa_enabled': False}).encode()),
            (200, b'old index'),
        ])
        result = deploy.observe_public(getter)
        self.assertEqual(result['release_id'], 'observed-old')
        self.assertEqual(result['index_sha256'], sha256(b'old index').hexdigest())
        self.assertEqual(getter.call_count, 2)

    def test_final_observation_failure_cannot_claim_rollback(self):
        getter = unittest.mock.Mock(side_effect=TimeoutError('private detail'))
        result = deploy.observe_public(getter)
        self.assertEqual(result, {'observation_failed': True, 'error_class': 'TimeoutError'})

    def test_existing_lock_is_opened_without_create_or_permission_change(self):
        with patch.object(deploy.os, 'open', return_value=42) as opened, patch.object(deploy.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFREG)):
            self.assertEqual(deploy.open_deploy_lock(), 42)
            self.assertFalse(opened.call_args.args[1] & deploy.os.O_CREAT)

    def test_missing_lock_is_created_exclusively(self):
        with patch.object(deploy.os, 'open', side_effect=[FileNotFoundError(),42]) as opened, patch.object(deploy.os, 'fstat', return_value=SimpleNamespace(st_mode=stat.S_IFREG)):
            self.assertEqual(deploy.open_deploy_lock(), 42)
            self.assertTrue(opened.call_args.args[1] & deploy.os.O_EXCL)

    def test_switch_only_loopback_upstreams_and_preserves_quarantine(self):
        source = '# Emergency report Q&A quarantine\nrespond /blocked 503\nreverse_proxy 127.0.0.1:18080\nreverse_proxy localhost:18000\nother:18080\n'
        target = deploy.private_proxy(source)
        self.assertIn('127.0.0.1:18580', target)
        self.assertIn('localhost:18500', target)
        self.assertIn('other:18080', target)
        self.assertIn('respond /blocked 503', target)

    def test_unknown_proxy_cannot_silently_switch(self):
        with self.assertRaises(ValueError):
            deploy.private_proxy('reverse_proxy 127.0.0.1:19080')

    def test_paused_environment_preserves_auth_and_data(self):
        original = {'SECRET_KEY': 'same-auth-secret', 'DATABASE_URL': 'test-db', 'TUSHARE_TOKEN': 'same-data-token',
                    'FULL_ANALYSIS_PHASE_TOKEN_CAP': '10000000', 'GEMINI_API_KEY': 'never-use', 'ENABLE_REPORT_QA': 'true'}
        target = deploy.closed_env(original)
        for field in ('SECRET_KEY', 'DATABASE_URL', 'TUSHARE_TOKEN', 'FULL_ANALYSIS_PHASE_TOKEN_CAP'):
            self.assertEqual(target[field], original[field])
        for field in deploy.OFF:
            self.assertEqual(target[field], 'false')
        for field in deploy.MODEL_KEYS:
            self.assertEqual(target[field], '')
        self.assertEqual(original['ENABLE_REPORT_QA'], 'true')

    def test_budget_cannot_change(self):
        with self.assertRaises(ValueError):
            deploy.closed_env({'FULL_ANALYSIS_PHASE_TOKEN_CAP': '20000000'})

    def test_newline_configuration_is_refused(self):
        with self.assertRaises(ValueError):
            deploy.closed_env({'FULL_ANALYSIS_PHASE_TOKEN_CAP': '10000000', 'SECRET_KEY': 'x\nGEMINI_API_KEY=y'})


if __name__ == '__main__':
    unittest.main()
