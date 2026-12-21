"""Offline catalog, lifecycle and gateway checks. All Docker calls use a test double."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from engine import Fault, Platform
from image_profiles import selectable_profile, translation_supported, verified_translation_id
from test_x86_arm_translation import FakeX86Docker, checked_profile
from kiloray_gateway import Gateway


class TranslationAdmissionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.docker = FakeX86Docker()
        self.app = Platform(self.root / 'control', self.docker, privileged=True)
        self.addCleanup(self.app.db.close)
        self.profile = checked_profile('digitalis')
        self.app._write_profiles({'arm': self.profile})

    def create(self, **changes):
        return self.app.create(dict(image='arm', bool_start=False, **changes), 'fixture')

    def test_receipt_covers_the_precise_image_mode_android_and_probe(self):
        valid = self.profile
        self.assertEqual(verified_translation_id(valid), valid['image_id'])
        for change in (dict(validated=1), dict(disabled=True), dict(architecture='arm64'),
                       dict(image_id='sha256:' + 'f' * 64), dict(arm_translation='ndk'),
                       dict(arm_translation=[]), dict(arm_translation_check=None), dict(android='15')):
            with self.subTest(change=change):
                self.assertFalse(selectable_profile(dict(valid, **change)))
        for key, bad in [('image_id', 'sha256:' + 'f' * 64), ('bridge', 'ndk'),
                         ('bridge_library', 'libnb.so'), ('guest_abi', 'arm64-v8a'),
                         ('apk_abi', 'x86_64'), ('apk_sha256', '0' * 64),
                         ('jni_result_verified', 1), ('checked_at', True), ('android', 15)]:
            with self.subTest(key=key):
                profile = copy.deepcopy(valid)
                profile['arm_translation_check'][key] = bad
                self.assertIsNone(verified_translation_id(profile))
        # Legacy successful receipts predate the Android field and were SDK 36 only.
        legacy = checked_profile('ndk')
        del legacy['arm_translation_check']['android']
        self.assertTrue(selectable_profile(legacy))
        self.assertFalse(selectable_profile(dict(legacy, android='15')))
        self.assertTrue(selectable_profile(dict(imported=True, validated=False)))

    def test_version_boundaries_and_import_preflight(self):
        for android in range(11, 19):
            for mode in ('ndk', 'houdini', 'digitalis'):
                with self.subTest(mode=mode, android=android):
                    expected = android == 16 if mode == 'digitalis' else 12 <= android <= 17
                    self.assertEqual(translation_supported(mode, android), expected)
                    self.assertEqual(selectable_profile(checked_profile(mode, str(android))), expected)
        archive = self.root / 'test.tar'
        archive.write_bytes(b'not a docker image')
        for mode, version in (('digitalis', '15'), ('ndk', '11'), ('houdini', '18')):
            with self.assertRaisesRegex(Fault, '版本'):
                self.app.import_image_tar(archive, android_version=version, arm_translation=mode)
        self.assertFalse(self.docker.calls)

    def test_digitalis_properties_only_advertise_x86_64_and_arm64(self):
        self.create(properties={'ro.product.model': 'Pixel 9 Pro'})
        cmd = next(c for c in self.docker.calls if c[0] == 'create')
        self.assertIn(self.profile['image_id'], cmd)
        self.assertNotIn(self.profile['reference'], cmd)
        self.assertIn('ro.product.model="Pixel 9 Pro"', cmd)
        self.assertIn('ro.dalvik.vm.native.bridge=libberberis_arm64.so', cmd)
        self.assertIn('ro.product.cpu.abilist=x86_64,arm64-v8a', cmd)
        self.assertIn('ro.product.cpu.abilist64=x86_64,arm64-v8a', cmd)
        self.assertIn('ro.dalvik.vm.isa.arm64=x86_64', cmd)
        self.assertIn('ro.enable.native.bridge.exec=0', cmd)
        self.assertIn('ro.enable.native.bridge.exec64=0', cmd)
        self.assertFalse(any(s.startswith(('ro.product.cpu.abilist32=', 'ro.dalvik.vm.isa.arm='))
                             or 'armeabi' in s for s in cmd))

    def test_user_properties_cannot_appoint_or_override_the_bridge(self):
        for key in set(Platform.ARM_TRANSLATION_PROPS['ndk']) | {
                'ro.product.cpu.abi', 'ro.system.product.cpu.abilist32', 'ro.zygote'}:
            with self.subTest(key=key), self.assertRaisesRegex(Fault, '转译'):
                self.create(properties={key: 'override'})
        with self.assertRaises(Fault):
            self.create(properties={'ro.product.model': 'X" ro.dalvik.vm.native.bridge=libfake.so "'})
        self.app._write_profiles({'arm': dict(reference='plain:test', android='16', architecture='amd64')})
        with self.assertRaisesRegex(Fault, '转译'):
            self.create(properties={'ro.dalvik.vm.native.bridge': 'libfake.so'})
        self.assertFalse(self.docker.calls)

    def test_missing_or_stale_evidence_never_mutates_a_guest(self):
        unchecked = dict(self.profile)
        del unchecked['arm_translation_check']
        self.app._write_profiles({'arm': unchecked})
        with self.assertRaisesRegex(Fault, 'ARM64'):
            self.create()
        self.assertFalse(self.docker.calls)
        self.app._write_profiles({'arm': self.profile})
        guest = self.create()['db_id']
        original = self.app.row(guest)['created']
        self.docker.calls.clear()
        with self.assertRaisesRegex(Fault, '转译'):
            self.app.recreate(guest, properties={'ro.product.cpu.abilist32': 'x86'}, wipe_data=True)
        with self.assertRaisesRegex(Fault, '版本'):
            self.app.recreate(guest, template={'aosp_version': '15'}, wipe_data=True)
        self.app._write_profiles({'arm': unchecked})
        with self.assertRaisesRegex(Fault, 'ARM64'):
            self.app.recreate(guest, wipe_data=True)
        self.assertTrue(all(cmd[:2] == ['image', 'inspect'] for cmd in self.docker.calls))
        self.assertEqual(self.app.row(guest)['created'], original)

    def test_restart_and_clone_check_the_container_image_before_changing_state(self):
        guest = self.create()['db_id']
        container = self.docker.containers['kiloray-' + guest]
        container['Image'] = self.profile['image_id']
        self.app.action('run', [guest])
        self.assertTrue(container['State']['Running'])
        self.docker.calls.clear()
        container['Image'] = 'sha256:' + 'f' * 64
        with self.assertRaisesRegex(Fault, 'ARM64'):
            self.app.action('reboot', [guest])
        with self.assertRaisesRegex(Fault, 'ARM64'):
            self.app.clone({'db_id': guest, 'user_name': 'copy'})
        container['Image'] = self.profile['image_id']
        container['State'] = {'Running': False, 'Status': 'exited'}
        self.app._write_profiles({'arm': dict(self.profile, validated=False)})
        with self.assertRaisesRegex(Fault, 'ARM64'):
            self.app.action('run', [guest])
        self.assertFalse(self.docker.calls)
        self.assertFalse(self.app.busy_instances)

    def test_gateway_keeps_pending_images_visible_but_not_selectable(self):
        gateway = Gateway('http://127.0.0.1:18194', self.root / 'gateway/id')
        invalid = dict(self.profile, name='pending', arm_translation_check={}, arm_translation_ready=True)
        gateway.call = gateway.legacy.call = Mock(return_value={'code': 200, 'data': {
            'list': [invalid, dict(self.profile, name='ready')]}})
        response = gateway.handle('GET', '/v1/get_img_list', {}, 'localhost')
        self.assertEqual([p['arm_translation_ready'] for p in response['data']], [False, True])
        gateway.call.return_value = {'code': 200, 'data': {'list': [invalid]}}
        response = gateway.handle('POST', '/container_api/v1/create',
                                  {'image_repository': 'pending'}, 'localhost', request_key='fixture')
        self.assertNotEqual(response['code'], 200)
        self.assertEqual([c.args[0] for c in gateway.call.call_args_list], ['/v1/get_img_list'] * 2)
