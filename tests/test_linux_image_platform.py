"""Linux release image selection and temporary boot checks, with a simulated Docker CLI."""
from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.linux import image
from android_images import SOURCES
from engine import Fault


class BaseImageTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.catalog = self.root / 'images.json'
        self.cid = 'a' * 64
        self.host = 'x86_64'
        self.record = dict(Config={}, Id='sha256:' + 'b' * 64, Architecture='amd64', Os='linux')
        self.state = 'ready\nx86_64\n36'
        self.cached = False
        self.calls = []
        stack.enter_context(patch.object(image.subprocess, 'run', side_effect=self.run_command))
        stack.enter_context(patch.object(image, 'docker', side_effect=self.docker))
        client = stack.enter_context(patch.object(image, 'Docker')).return_value
        client.info.side_effect = lambda: {'OSType': 'linux', 'Architecture': self.host}
        client.run.side_effect = self.image_command
        self.images = set()
        stack.enter_context(patch.object(image.time, 'sleep'))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def image_command(self, args, timeout=30):
        self.calls.append(args)
        if args[:2] == ['image', 'inspect']:
            if not self.cached or args[2] not in self.images:
                raise Fault('Docker: No such image: ' + args[2], 502)
            return json.dumps([self.record])
        if args[0] == 'pull':
            self.cached = True
            self.images = {args[-1]}
            self.record['RepoDigests'] = [args[-1]]
            return ''
        if args[:2] == ['image', 'tag']:
            self.assertEqual(args[2], self.record['Id'])
            self.images.add(args[-1])
            return ''
        raise AssertionError(args)

    def run_command(self, cmd, **kwargs):
        self.assertEqual(cmd[:len(image.DOCKER)], image.DOCKER)
        args = cmd[len(image.DOCKER):]
        self.calls.append(args)
        if args[0] == 'stop':
            self.assertEqual(args[-1], self.cid)
        else:
            raise AssertionError(args)
        return SimpleNamespace(returncode=0)

    def docker(self, *args, **kwargs):
        args = list(args)
        self.calls.append(args)
        if args[0] == 'run':
            self.assertIn('--pull=never', args)
            self.assertIn(self.record['Id'], args)
            self.assertNotIn('--publish', args)
            return self.cid
        if args[0] == 'exec':
            self.assertEqual(args[1], self.cid)
            self.assertIn('ro.product.cpu.abi', args[-1])
            self.assertIn('sys.boot_completed', args[-1])
            return self.state
        raise AssertionError(args)

    def test_linux_amd64_pulls_the_matching_manifest_and_checks_guest_abi(self):
        for host in ('x86_64', 'amd64'):
            with self.subTest(host=host):
                self.host, self.cached = host, False
                self.calls.clear()
                self.catalog.unlink(missing_ok=True)
                image.prepare(self.root, False, mode='off')
                self.assertIn(['pull', '--quiet', '--platform', 'linux/amd64',
                               'redroid/redroid@' + SOURCES['redroid/redroid:16.0.0-latest']['amd64']], self.calls)
                self.assertIn('linux/amd64', next(args for args in self.calls if args[0] == 'run'))
                self.assertEqual(self.calls[-1][0], 'stop')
                profile = json.loads(self.catalog.read_text())['redroid16']
                self.assertEqual(profile['architecture'], 'x86_64')
                self.assertEqual(profile['boot_abi'], 'x86_64')
                self.assertTrue(profile['validated'])
                self.assertEqual(profile['image_id'], self.record['Id'])

    def test_arm64_and_existing_catalog_are_preserved(self):
        self.host, self.state = 'aarch64', 'ready\narm64-v8a\n36'
        self.record['Architecture'] = 'arm64'
        image.prepare(self.root, False)
        self.assertIn(['pull', '--quiet', '--platform', 'linux/arm64',
                       'redroid/redroid@' + SOURCES['redroid/redroid:16.0.0_64only-latest']['arm64']], self.calls)
        before = self.catalog.read_bytes()
        self.calls.clear()
        image.prepare(self.root, False)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_no_pull_refuses_an_absent_image_and_wrong_platform_never_boots(self):
        with self.assertRaises(Fault):
            image.prepare(self.root, True)
        self.assertFalse(self.cached)
        self.record['Architecture'] = 'arm64'
        with self.assertRaises(Fault):
            image.prepare(self.root, False)
        self.assertFalse(any(args[0] == 'run' for args in self.calls))
        self.assertFalse(self.catalog.exists())

    def test_version_selection_uses_single_download_on_fresh_and_preserves_images_on_upgrade(self):
        self.state = 'ready\nx86_64\n33'
        image.prepare(self.root, android='13')
        self.assertEqual(json.loads(self.catalog.read_text())['redroid13']['android'], '13')
        self.assertEqual([c[-1] for c in self.calls if c[0] == 'pull'],
                         ['redroid/redroid@' + SOURCES['redroid/redroid:13.0.0-latest']['amd64']])
        self.state = 'ready\nx86_64\n27'
        image.prepare(self.root, android='8')
        self.assertEqual(set(json.loads(self.catalog.read_text())), {'redroid13', 'redroid8'})

    def test_automatic_bridge_falls_back_to_stock_but_required_is_strict(self):
        with patch.object(image, 'ensure_translation', side_effect=Fault('probe failed')) as run:
            self.assertEqual(image.prepare(self.root), 'redroid16')
            self.assertEqual(run.call_count, 1)
            rec = json.loads(self.catalog.read_text())['redroid16']
            self.assertTrue(rec['validated'])
            self.assertNotIn('arm_translation', rec)
            with self.assertRaisesRegex(Fault, 'probe failed'):
                image.prepare(self.root, mode='required')
            self.assertEqual(run.call_count, 2)
            self.assertEqual(sum(c[0]=='pull' for c in self.calls), 1)
            self.assertEqual(sum(c[0]=='run' for c in self.calls), 1)

    def test_wrong_guest_abi_or_release_can_never_be_published_as_validated(self):
        for state in ('ready\narm64-v8a\n36', 'ready\nx86_64\n33', 'ready'):
            self.state = state
            with self.subTest(state=state), self.assertRaisesRegex(RuntimeError, '架构或系统版本'):
                image.prepare(self.root, False)
            self.assertEqual(self.calls[-1], ['stop', '--timeout', '5', self.cid])
            self.assertFalse(self.catalog.exists())


if __name__ == '__main__':
    unittest.main()
