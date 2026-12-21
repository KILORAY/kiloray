"""Release allowlist and Git index tests run against synthetic data only."""
import importlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

release = importlib.import_module('export-source')


class SourceReleaseTests(unittest.TestCase):
    def test_public_files_and_unexpected_paths(self):
        for name in ('.claude/settings.json', 'desktop/.gitignore', 'LICENSE', 'resources/net/cacert.pem'):
            self.assertEqual(str(release.validate_path(name)), name)
        for name in ('', '../other', '/tmp/key', 'market/admin.py', 'server/Secrets/x.txt',
                     'desktop/.env.production', 'tools/backup.sqlite3', 'server/x.pfx',
                     'resources/keys/custom.pem', 'server/private/trust.json',
                     'desktop/test.kplug', 'tests/file.har', '.claude/settings.local.json'):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                release.validate_path(name)

    def test_unreviewed_ca_bundle_fails_closed(self):
        with self.assertRaises(SystemExit):
            release.scan_content('resources/net/cacert.pem', b'other data')

    @unittest.skipUnless(shutil.which('git'), 'requires Git')
    def test_check_index_catches_extra_file_and_edited_worktree(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(release, 'ROOT', Path(tmp)):
            root = Path(tmp)
            subprocess.run(['git', 'init', '-q'], cwd=root, check=True)
            file = root / 'README.md'
            file.write_bytes(b'initial')
            subprocess.run(['git', 'add', '--', file.name], cwd=root, check=True)
            with self.assertRaises(SystemExit):
                release.staged_files(['LICENSE'])
            staged = release.staged_files([file.name])
            release.check_blob(file.name, file.read_bytes(), '100644', staged)
            with self.assertRaises(SystemExit):
                release.check_blob(file.name, file.read_bytes(), '100755', staged)
            file.write_bytes(b'edited')
            with self.assertRaises(SystemExit):
                release.check_blob(file.name, file.read_bytes(), '100644', staged)
