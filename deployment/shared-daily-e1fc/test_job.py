"""Offline safety tests: no Docker, network, model or database connection."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import run as job
from worker import assert_window


class JobSafetyTests(unittest.TestCase):
    def test_suggestions_release_requires_its_exact_image(self):
        self.assertIn((job.IMAGE, job.SUGGESTIONS_RELEASE), job.BASELINES)
        self.assertNotIn((job.REPAIR_IMAGE, job.SUGGESTIONS_RELEASE), job.BASELINES)
        self.assertNotIn((job.IMAGE, job.REPAIR_RELEASE), job.BASELINES)

    def test_repair_release_requires_its_exact_image(self):
        self.assertIn((job.REPAIR_IMAGE, job.REPAIR_RELEASE), job.BASELINES)
        self.assertNotIn((job.PREVIOUS_IMAGE, job.REPAIR_RELEASE), job.BASELINES)
        self.assertNotIn((job.REPAIR_IMAGE, 'chat-g23-e1fc419df794'), job.BASELINES)
        self.assertNotIn((job.REPAIR_IMAGE, 'unknown'), job.BASELINES)

    def test_baselines_bind_release_and_image(self):
        self.assertIn((job.BASE_IMAGE, 'chat-contract-7ce9cd9a50ca'), job.BASELINES)
        self.assertIn((job.PREVIOUS_IMAGE, 'chat-g23-e1fc419df794'), job.BASELINES)
        self.assertNotIn((job.BASE_IMAGE, 'chat-g23-e1fc419df794'), job.BASELINES)
        self.assertNotIn((job.IMAGE, 'unknown'), job.BASELINES)

    def test_collection_opens_at_1610_beijing(self):
        assert_window('2026-11-17', datetime(2026, 11, 17, 8, 10, tzinfo=timezone.utc))

    def test_collection_allows_limited_retry_window(self):
        assert_window('2026-11-17', datetime(2026, 11, 17, 8, 59, tzinfo=timezone.utc))

    def test_collection_refuses_morning(self):
        with self.assertRaises(ValueError):
            assert_window('2026-11-17', datetime(2026, 11, 17, 2, 30, tzinfo=timezone.utc))

    def test_collection_refuses_1700(self):
        with self.assertRaises(ValueError):
            assert_window('2026-11-17', datetime(2026, 11, 17, 9, tzinfo=timezone.utc))

    def test_collection_refuses_another_market_day(self):
        with self.assertRaises(ValueError):
            assert_window('2026-11-17', datetime(2026, 11, 18, 8, 10, tzinfo=timezone.utc))

    def test_collection_refuses_naive_time(self):
        with self.assertRaises(ValueError):
            assert_window('2026-11-17', datetime(2026, 11, 17, 16, 10))

    def test_only_data_credentials_are_copied(self):
        env = job.job_environment({'DATABASE_URL': 'postgresql+asyncpg://test/db', 'TUSHARE_TOKEN': 'data-only',
                                   'GEMINI_API_KEY': 'never-copy', 'GOOGLE_CLIENT_ID': 'never-copy',
                                   'SOME_VENDOR_TOKEN': 'never-copy', 'SECRET_KEY': 'never-copy'}, {}, 'collect')
        self.assertEqual(env['TUSHARE_TOKEN'], 'data-only')
        self.assertEqual(env['DATABASE_URL'], 'postgresql+asyncpg://test/db')
        self.assertNotIn('never-copy', env.values())
        self.assertEqual(env['SOME_VENDOR_TOKEN'], '')

    def test_inspection_has_no_data_token(self):
        env = job.job_environment({'DATABASE_URL': 'postgresql+asyncpg://test/db', 'TUSHARE_TOKEN': 'never-copy'}, {}, 'inspect')
        self.assertEqual(env['TUSHARE_TOKEN'], '')

    def test_image_model_credentials_are_overridden(self):
        env = job.job_environment({'DATABASE_URL': 'postgresql+asyncpg://test/db'},
                                  {'ANTHROPIC_API_KEY': 'never-copy', 'DEEPSEEK_API_KEY_STAGING': 'never-copy'}, 'inspect')
        for key in ('GEMINI_API_KEY', 'OPENAI_API_KEY', 'DEEPSEEK_API_KEY', 'ANTHROPIC_API_KEY', 'DEEPSEEK_API_KEY_STAGING'):
            self.assertEqual(env[key], '')
        for key in job.OFF:
            self.assertEqual(env[key], 'false')

    def test_database_is_required(self):
        with self.assertRaises(ValueError):
            job.job_environment({}, {}, 'inspect')

    def test_collection_requires_data_credential(self):
        with self.assertRaises(ValueError):
            job.job_environment({'DATABASE_URL': 'postgresql+asyncpg://test/db'}, {}, 'collect')

    def test_configuration_newline_cannot_add_credentials(self):
        with self.assertRaises(ValueError):
            job.job_environment({'DATABASE_URL': 'test\nOPENAI_API_KEY=bad'}, {}, 'inspect')

    def test_window_refusal_happens_before_docker_or_state_directory(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'run.py').write_bytes(Path(job.__file__).read_bytes())
            (root/'worker.py').write_bytes((Path(job.__file__).parent/'worker.py').read_bytes())
            from hashlib import sha256
            manifest = {'commit': job.COMMIT, 'image': job.IMAGE, 'approved_market_date': '2026-11-17',
                        'files': {name: sha256((root/name).read_bytes()).hexdigest() for name in ('run.py','worker.py')}}
            (root/'manifest.json').write_text(json.dumps(manifest))
            with patch.object(job, '__file__', str(root/'run.py')), patch.object(sys, 'argv', ['run.py', 'collect']), \
                 patch.object(job, 'assert_window', side_effect=ValueError('outside')), patch.object(job, 'inspect') as docker:
                with self.assertRaises(ValueError):
                    job.main()
                docker.assert_not_called()
                self.assertFalse((root/'state').exists())


if __name__ == '__main__':
    unittest.main()
