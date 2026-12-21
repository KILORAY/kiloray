"""Offline Docker double and mocked HTTP calls. No real image loads or sockets."""
import base64
import io
import json
import pathlib
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from engine import Fault, Platform
from kiloray_gateway import Gateway

IMAGE_ID = 'sha256:' + 'e' * 64


class ImageDockerDouble:
    def __init__(self):
        self.calls = []
        self.before_load = lambda: None
        self.load_result = 'Loaded image: local/android:16\n'
        self.arch = 'x86_64'
        self.inspect_result = json.dumps([dict(Id=IMAGE_ID, Architecture='amd64', Os='linux')])

    def info(self):
        return dict(OSType='linux', Architecture=self.arch)

    def run(self, args, timeout=25):
        self.calls.append((args, timeout))
        if args[:2] == ['load', '-i']:
            self.before_load()
            return self.load_result
        if args[:2] == ['image', 'inspect']:
            return self.inspect_result
        raise AssertionError(args)


class ImageImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.archive = self.root / 'test-build.tar'
        self.archive.write_bytes(b'Docker double only')
        self.docker = ImageDockerDouble()
        self.app = Platform(self.root, self.docker)
        self.addCleanup(self.app.db.close)

    def test_import_preserves_existing_profiles_and_does_not_claim_validation(self):
        old = self.app.profiles()
        result = self.app.import_image_tar(self.archive, 'test build', 16, 'ndk')
        self.assertEqual(result, dict(name='test-build', reference='local/android:16', image_id=IMAGE_ID,
                                     architecture='x86_64', android='16', arm_translation='ndk', imported=True))
        profiles = self.app.profiles()
        profile = profiles.pop('test-build')
        self.assertEqual(profiles, old)
        self.assertFalse(profile['validated'])
        self.assertEqual(profile['image_id'], IMAGE_ID)
        self.assertEqual(profile['arm_translation'], 'ndk')
        self.assertEqual(self.docker.calls[0], (['load', '-i', str(self.archive)], 600))

    def test_archive_stem_and_optional_translation(self):
        self.docker.arch = 'arm64'
        self.docker.load_result = 'Loaded image ID: ' + IMAGE_ID
        self.docker.inspect_result = json.dumps([dict(Architecture='aarch64', Id=IMAGE_ID, Os='linux')])
        result = self.app.import_image_tar(str(self.archive), arm_translation='')
        self.assertEqual(result['name'], 'test-build')
        self.assertEqual(result['architecture'], 'arm64')
        self.assertIsNone(result['arm_translation'])
        self.assertNotIn('arm_translation', self.app.profiles()['test-build'])

    def test_loader_persists_only_accepted_image_defaults(self):
        self.docker.arch = 'aarch64'
        metadata = {'Id': IMAGE_ID, 'Architecture': 'arm64', 'Os': 'linux', 'Config': {'Labels': {'example': 'fixture'}}}
        self.docker.inspect_result = json.dumps([metadata])
        defaults = {'width': 480, 'height': 854}
        with patch('image_defaults.read_image_defaults', return_value=defaults) as inspect:
            self.app.import_image_tar(self.archive, 'accepted', android_version=15)
        inspect.assert_called_once_with(metadata, '15')
        self.assertEqual(self.app.profiles()['accepted']['kiloray_defaults'], defaults)
        with patch('image_defaults.read_image_defaults', side_effect=Fault('Invalid image defaults', 400)):
            with self.assertRaises(Fault):
                self.app.import_image_tar(self.archive, 'invalid')
        self.assertNotIn('invalid', self.app.profiles())

    def test_wallpaper_defaults_label_requires_matching_android_version(self):
        self.docker.arch = 'arm64'
        defaults = {'version': 1, 'android': 16, 'wallpaper': True}
        encoded = base64.b64encode(json.dumps(defaults).encode()).decode()
        self.docker.inspect_result = json.dumps([{'Id': IMAGE_ID, 'Architecture': 'arm64', 'Os': 'linux', 'Config': {
            'Labels': {'app.kiloray.defaults': encoded}}}])
        with self.assertRaises(Fault) as error:
            self.app.import_image_tar(self.archive, 'wallpaper', android_version='15')
        self.assertEqual(error.exception.code, 400)
        self.assertNotIn('wallpaper', self.app.profiles())
        self.app.import_image_tar(self.archive, 'wallpaper', android_version='16')
        self.assertEqual(self.app.profiles()['wallpaper']['kiloray_defaults'], defaults)
        self.assertFalse(self.app.profiles()['wallpaper']['validated'])

    def test_foreign_host_or_bridge_architecture_never_registers_a_profile(self):
        saved = self.app.profiles_file.read_bytes()
        for host, arch, os_name, bridge in [
                ('amd64', 'arm64', 'linux', None), ('aarch64', 'amd64', 'linux', 'ndk'),
                ('arm64', 'arm64', 'linux', 'houdini'), ('amd64', 'amd64', 'windows', None),
                ('riscv64', 'riscv64', 'linux', None), ('x86_64', '386', 'linux', None)]:
            with self.subTest(host=host, arch=arch, os_name=os_name, bridge=bridge):
                self.docker.arch = host
                self.docker.inspect_result = json.dumps([dict(Architecture=arch, Id=IMAGE_ID, Os=os_name)])
                with self.assertRaises(Fault) as error:
                    self.app.import_image_tar(self.archive, arm_translation=bridge)
                self.assertEqual(error.exception.code, 409)
                self.assertEqual(self.app.profiles_file.read_bytes(), saved)

    def test_disabled_native_and_normalized_names_conflict_before_load(self):
        profiles = self.app.profiles()
        profiles.update({'test-build': {'disabled': True}, 'native': {'native_runtime': True, 'validated': False},
                         'x' * 64: {'validated': True}})
        self.app.profiles_file.write_text(json.dumps(profiles))
        for name in ('redroid16', 'test build', '---native---', 'x' * 65, None):
            with self.subTest(name=name), self.assertRaises(Fault) as error:
                self.app.import_image_tar(self.archive, name)
            self.assertEqual(error.exception.code, 409)
        self.assertEqual(self.app.profiles(), profiles)
        self.assertFalse(self.docker.calls)

    def test_invalid_android_and_translation_are_rejected_before_load(self):
        for field, values in [('android_version', [0, 100, False, 16.5, '01', '16.0', '١٦', None, '']),
                              ('arm_translation', ['unknown', 'NDK', 1, [], {}])]:
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(Fault) as error:
                    self.app.import_image_tar(self.archive, **{field: value})
                self.assertEqual(error.exception.code, 400)
        self.assertFalse(self.docker.calls)

    def test_concurrent_import_uses_shared_lock_and_leaves_inventory_readable(self):
        second = Platform(self.root, ImageDockerDouble())
        self.addCleanup(second.db.close)
        started, release = threading.Event(), threading.Event()

        def hold_load():
            started.set()
            self.assertTrue(release.wait(5))

        self.docker.before_load = hold_load
        with ThreadPoolExecutor(max_workers=1) as pool:
            receipt = pool.submit(self.app.import_image_tar, self.archive)
            try:
                self.assertTrue(started.wait(5))
                self.assertNotIn('test-build', self.app.profiles())
                with self.assertRaises(Fault) as error:
                    second.import_image_tar(self.archive)
                self.assertEqual(error.exception.code, 409)
                self.assertFalse(second.docker.calls)
            finally:
                release.set()
            self.assertEqual(receipt.result()['name'], 'test-build')
        second.import_image_tar(self.archive, 'other')
        self.assertEqual(set(self.app.profiles()), {'redroid16', 'test-build', 'other'})

    def test_atomic_replace_failure_preserves_old_catalog_and_cleans_pending_file(self):
        before = self.app.profiles_file.read_bytes()
        with patch('engine.os.replace', side_effect=OSError('write failed')), self.assertRaises(OSError):
            self.app.import_image_tar(self.archive)
        self.assertEqual(self.app.profiles_file.read_bytes(), before)
        self.assertEqual(list(self.root.glob('images-*.json')), [])

    def test_failed_load_or_inspection_never_registers_a_profile(self):
        for output, inspection in [('no images', '[]'), ('Loaded image: fixture', '[]'),
                                   ('Loaded image: missing-id', '[{"Architecture":"amd64"}]'),
                                   ('Loaded image: bad-id', '[{"Architecture":"amd64","Id":"short"}]'),
                                   ('Loaded image: broken', '{'), ('Loaded image: missing', '[{}]')]:
            self.docker.load_result, self.docker.inspect_result = output, inspection
            with self.assertRaises(Fault) as error:
                self.app.import_image_tar(self.archive)
            self.assertEqual(error.exception.code, 502)
            self.assertNotIn('test-build', self.app.profiles())

    def test_long_timeout_only_applies_to_import(self):
        gateway = Gateway('http://127.0.0.1:18194', self.root / 'identity')
        for path, body, timeout in [('/api/images/import', {}, 660), ('/v1/get_img_list', None, 40),
                                    ('/container_api/v1/create', {}, 40)]:
            with patch('kiloray_gateway.urllib.request.urlopen', return_value=io.BytesIO(b'{}')) as fetch:
                gateway.call(path, body)
                self.assertEqual(fetch.call_args.kwargs['timeout'], timeout)
