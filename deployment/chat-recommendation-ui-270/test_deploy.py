"""Offline checks for frontend-only scope, immutable assets and actual observation."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('ui_deploy', Path(__file__).with_name('deploy.py'))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def backend_fixture() -> dict:
    values = {'DEPLOYMENT_RELEASE_ID': deploy.BACKEND_RELEASE,
              'FULL_ANALYSIS_PHASE_TOKEN_CAP': '10000000',
              **{name: 'false' for name in deploy.OFF},
              **{name: '' for name in deploy.MODEL_KEYS}, 'SECRET_KEY': 'not-exported'}
    return {'Id': 'same-container', 'Image': deploy.BACKEND_IMAGE,
            'State': {'StartedAt': 'unchanged-start'},
            'Config': {'Env': [k + '=' + v for k, v in values.items()]}}


class FrontendOnlyTests(unittest.TestCase):
    def test_proxy_preserves_api_and_quarantine(self):
        original = 'respond /blocked 503\nreverse_proxy 127.0.0.1:18080\nreverse_proxy localhost:18000\n'
        result = deploy.private_proxy(original)
        self.assertIn('127.0.0.1:18580', result)
        self.assertIn('localhost:18000', result)
        self.assertNotIn('18500', result)
        self.assertIn('respond /blocked 503', result)

    def test_proxy_unknown_frontend_fails_closed(self):
        with self.assertRaises(ValueError):
            deploy.private_proxy('reverse_proxy localhost:18000')

    def test_compose_targets_only_frontend_with_no_dependencies(self):
        result = deploy.frontend_command(['docker', 'compose'], Path('/controlled/candidate.json'))
        self.assertEqual(result[-1], 'frontend')
        self.assertNotIn('backend', result)
        self.assertIn('--no-deps', result)
        self.assertIn('--no-build', result)

    def test_backend_snapshot_carries_identity_without_exporting_environment(self):
        result = deploy.backend_snapshot(backend_fixture())
        self.assertEqual(result['id'], 'same-container')
        self.assertTrue(result['report_and_generation_closed'])
        self.assertNotIn('not-exported', json.dumps(result))

    def test_backend_environment_change_changes_digest(self):
        first = backend_fixture(); second = backend_fixture()
        second['Config']['Env'].append('NEW_CONFIGURATION=changed')
        self.assertNotEqual(deploy.backend_snapshot(first)['environment_sha256'],
                            deploy.backend_snapshot(second)['environment_sha256'])

    def test_model_or_report_reopening_is_rejected(self):
        for field, value in [('GEMINI_API_KEY', 'do-not-use'), ('ENABLE_REPORT_QA', 'true')]:
            fixture = backend_fixture()
            fixture['Config']['Env'].append(field + '=' + value)
            with self.assertRaises(ValueError):
                deploy.backend_snapshot(fixture)

    def test_new_assets_are_added_without_overwriting_old_resources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'dist'; shared = root / 'shared'
            (source / 'assets').mkdir(parents=True); shared.mkdir()
            (shared / 'old.js').write_bytes(b'old-version')
            (source / 'assets/new.js').write_bytes(b'new-version')
            digest = sha256(b'new-version').hexdigest()
            self.assertEqual(deploy.append_assets(source, shared, {'assets/new.js': digest}), 1)
            self.assertEqual((shared / 'old.js').read_bytes(), b'old-version')
            self.assertEqual((shared / 'new.js').read_bytes(), b'new-version')

    def test_same_name_different_hash_is_never_overwritten(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'dist'; shared = root / 'shared'
            (source / 'assets').mkdir(parents=True); shared.mkdir()
            (source / 'assets/same.js').write_bytes(b'new'); (shared / 'same.js').write_bytes(b'old')
            with self.assertRaises(ValueError):
                deploy.append_assets(source, shared, {'assets/same.js': sha256(b'new').hexdigest()})
            self.assertEqual((shared / 'same.js').read_bytes(), b'old')

    def test_final_observation_uses_actual_page_even_with_old_backend_release(self):
        getter = Mock(side_effect=[(200, json.dumps({'release_id': deploy.BACKEND_RELEASE,
            'status': 'ready', 'report_qa_enabled': False}).encode()), (200, b'new-frontend')])
        result = deploy.observe_public(getter)
        self.assertEqual(result['backend_release_id'], deploy.BACKEND_RELEASE)
        self.assertEqual(result['index_sha256'], sha256(b'new-frontend').hexdigest())

    def test_final_observation_error_does_not_falsely_report_rollback(self):
        result = deploy.observe_public(Mock(side_effect=TimeoutError('not-exported')))
        self.assertEqual(result, {'observation_failed': True, 'error_class': 'TimeoutError'})


if __name__ == '__main__':
    unittest.main()
