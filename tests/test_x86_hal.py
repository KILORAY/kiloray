"""Check release content and pinned profile selection without starting Docker."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import digitalis
import runtime_paths as paths


class X86HalTests(unittest.TestCase):
    def test_package_checks_every_service_including_camera_and_health(self):
        from deploy.linux.package import verify_hal
        for source, target in paths.X86_HAL.items():
            if not target.startswith('bin/hw/'):
                continue
            path = paths.RESOURCES / source
            manifest = path.with_name('manifest.json').read_bytes()
            binary = path.read_bytes()
            with self.subTest(service=source):
                verify_hal(path.name, binary, manifest)
                with self.assertRaisesRegex(ValueError, path.name):
                    verify_hal(path.name, binary[:-1] + bytes([binary[-1] ^ 1]), manifest)
                with self.assertRaisesRegex(ValueError, path.name):
                    verify_hal(path.name, binary, json.dumps(dict(json.loads(manifest), abi='arm64')))

    def test_elf_and_sources_match_manifests(self):
        for folder, source in [('hal-x86_64', 'sensors_service.cpp'),
                               ('camera-x86_64', 'camera_aidl_service.cpp'),
                               ('radio-aidl-x86_64', 'radio_aidl_service.cpp')]:
            root = paths.RESOURCES / folder
            manifest = json.loads((root / 'manifest.json').read_text())
            binary = next(root.glob('*-service')).read_bytes()
            self.assertEqual(binary[:5], b'\x7fELF\x02')
            self.assertEqual(int.from_bytes(binary[18:20], 'little'), 62)
            self.assertEqual(manifest['abi'], 'x86_64')
            self.assertEqual(manifest['sha256'], hashlib.sha256(binary).hexdigest())
            self.assertEqual(manifest['source_sha256'], hashlib.sha256(
                (paths.PROJECT / 'native' / source).read_bytes()).hexdigest())
            if folder == 'radio-aidl-x86_64':
                network = paths.PROJECT / 'native/minradio/libminradio/network/RadioNetwork.cpp'
                self.assertEqual(manifest['network_source_sha256'], hashlib.sha256(network.read_bytes()).hexdigest())

    def test_vendor_settings_preserve_translation(self):
        root = paths.RESOURCES / 'radio-aidl-x86_64'
        stock = (root / 'stock-build.prop').read_text()
        translated = (root / 'digitalis-build.prop').read_text()
        self.assertEqual(translated, digitalis.configure_vendor(stock))
        self.assertIn('ro.radio.noril=no', stock.splitlines())
        original = translated.replace('ro.radio.noril=no', 'ro.radio.noril=yes')
        self.assertEqual(hashlib.sha256(original.encode()).hexdigest(),
            '734a9e3e86a292011e171f9be4f6e74fab2e1f85ef5fc3071438bb18a47497a1')

    def test_el9_mount_selection(self):
        for name in paths.X86_HAL:
            self.assertTrue((paths.RESOURCES / name).is_file())
        profile = dict(image_id='translated', arm_translation='digitalis', overlay_sha256=digitalis.OVERLAY_SHA256)
        with patch('runtime_paths.platform.release', return_value=paths.EL9_KERNEL), \
             patch.object(Path, 'is_dir', return_value=True), patch.object(Path, 'is_file', return_value=True), \
             patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'stat') as stat:
            stat.return_value.st_uid = 0
            stat.return_value.st_mode = 0o755
            self.assertEqual(paths.android_mounts('other', profile), [])
            self.assertEqual(paths.android_mounts('translated', {**profile,'overlay_sha256':'wrong'}), [])
            for kind, image in [('stock', digitalis.BASE_ID), ('digitalis', 'translated')]:
                args = paths.android_mounts(image, profile)
                vendor = [a for a in args if 'target=/vendor/' in a]
                self.assertEqual(len(vendor), 20)
                self.assertTrue(all(a.endswith(',readonly') for a in vendor))
                self.assertTrue(any(kind+'-build.prop,target=/vendor/build.prop,' in a for a in vendor))
            with patch('runtime_paths.intel_legacy_gpu',return_value=True):
                mounts = paths.android_mounts('translated',dict(profile,gpu='host',gpu_node='/dev/dri/renderD129'))
                self.assertTrue(any('target=/vendor/lib64/hw/gralloc.kiloray.so,readonly' in a for a in mounts))
                self.assertFalse(any('gralloc.kiloray' in a for a in paths.android_mounts('translated',dict(profile,gpu='guest'))))
            stat.return_value.st_mode = 0o644
            with self.assertRaisesRegex(RuntimeError, '执行权限'):
                paths.android_mounts('translated', profile)
