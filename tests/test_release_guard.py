import unittest

from scripts.release import allowed_path


class ReleasePathGuard(unittest.TestCase):
    def test_only_named_workflow_allowed(self):
        for path in (
            '.github/workflows/acceptance.yml', '.gitignore', 'docs/report.md',
            'server/main.py', 'requirements-acceptance.lock',
        ):
            with self.subTest(path=path):
                self.assertTrue(allowed_path(path))
        for path in (
            '.github/workflows/other.yml', '.github/workflows/acceptance.yaml',
            '.github/README.md', '.github/workflows/acceptance.yml/file.py',
            '.github/workflows/.gitignore', 'nested/.gitignore',
            'docs/config.yaml', '.data/private.py', 'node_modules/example.py',
        ):
            with self.subTest(path=path):
                self.assertFalse(allowed_path(path))
