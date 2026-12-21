"""No component downloads, system images or APKs are needed for these tests."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tempfile
from unittest import TestCase, mock
from zipfile import ZipFile

from engine import Fault
import gms_bundle as bundle


def digest(data):
    return sha256(data).hexdigest()


class ReleaseTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_only_explicit_requests_for_the_target_build(self):
        args = dict(include_gms=True, require_gms=True, android=16, architecture='arm64', base=bundle.BASE)
        bundle.validate_request(args)
        bundle.validate_request({})
        for change in [dict(include_gms='yes'), dict(require_gms=False), dict(android=15),
                       dict(architecture='amd64'), dict(base='example.invalid/android:16')]:
            with self.subTest(change=change), self.assertRaises(Fault):
                bundle.validate_request(dict(args, **change))

    def test_overflow_truncation_and_mismatched_digest_rejected(self):
        for payload in (b'1234', b'12', b'abc'):
            with self.assertRaises(Fault):
                bundle._verified_stream(BytesIO(payload), BytesIO(), 3, digest(b'123'))
        out = BytesIO()
        bundle._verified_stream(BytesIO(b'123'), out, 3, digest(b'123'))
        self.assertEqual(out.getvalue(), b'123')

    def test_x86_requires_pinned_overlay_and_fresh_jni_receipt(self):
        import digitalis
        from test_x86_arm_translation import checked_profile
        args = dict(include_gms=True, require_gms=True, android=16, architecture='amd64', base=bundle.X86_BASE)
        bundle.validate_request(args)
        for key, value in [('require_gms', False), ('android', 17), ('base', bundle.BASE),
                           ('architecture', 'arm64')]:
            with self.subTest(key=key), self.assertRaises(Fault):
                bundle.validate_request(dict(args, **{key: value}))
        profile = dict(checked_profile('digitalis'), reference=bundle.X86_BASE, overlay_sha256=digitalis.OVERLAY_SHA256)
        layers = ['sha256:e60f58361d455fd8c1aae141e009755d9925f5c5df9792075e55dfbe998017c9', 'one', 'two']
        image = dict(Id=profile['image_id'], RootFS={'Layers': layers})
        bundle.verify_source(profile, image, 'amd64')
        for change in [dict(overlay_sha256='stale'), dict(validated=False), dict(arm_translation_check={})]:
            with self.assertRaises(Fault):
                bundle.verify_source(dict(profile, **change), image, 'amd64')
        with self.assertRaises(Fault):
            bundle.verify_source(profile, dict(image, RootFS={'Layers': layers + ['other']}), 'amd64')

    def test_x86_rejects_stale_clients_even_if_named_correctly(self):
        archive = BytesIO()
        with ZipFile(archive, 'w') as out:
            for path in bundle.X86_APKS:
                out.writestr('system/' + path, b'not a verified APK')
        with ZipFile(archive) as z:
            with self.assertRaisesRegex(Fault, '缺少 x86_64'):
                bundle._files(z, self.root / 'missing', 'amd64')
            with self.assertRaisesRegex(Fault, '校验失败'):
                bundle._files(z, self.root / 'wrong', 'amd64', z)

    def test_download_cache_revalidated_and_partial_download_not_published(self):
        def response(payload):
            result = BytesIO(payload)
            result.status = 200
            result.geturl = lambda: 'https://fixture.invalid/bundle.zip'
            return result
        with mock.patch.multiple(bundle, SIZE=3, SHA256=digest(b'zip')), \
                mock.patch('urllib.request.urlopen', side_effect=[response(b'zip'), response(b'bad')]) as fetch:
            cached = bundle._release(self.root)
            self.assertEqual(cached.read_bytes(), b'zip')
            self.assertEqual(bundle._release(self.root), cached)
            self.assertEqual(fetch.call_count, 1)
            cached.write_bytes(b'aaa')
            with self.assertRaises(Fault):
                bundle._release(self.root)
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(cached.read_bytes(), b'aaa')
            self.assertEqual(list(cached.parent.iterdir()), [cached])

    def test_only_fixed_apks_and_matching_configuration_are_staged(self):
        part = self.root / 'context'
        part.mkdir()
        dockerfile = part / 'Dockerfile'
        dockerfile.write_text('FROM redroid\n')
        archive = self.root / 'test.zip'
        apps = {k: (p, digest(p.encode())) for k, (p, _) in bundle.APKS.items()}
        with ZipFile(archive, 'w') as z:
            z.writestr('system/product/etc/sysconfig/google.xml',
                       '<config><allow-in-power-save package="com.google.android.gms"/>'
                       '<allow-in-power-save-except-idle package="com.android.vending"/>'
                       '<allow-ignore-location-settings package="unrelated"/></config>')
            z.writestr('system/../../escape', 'bad')
            z.writestr('system/product/etc/init/gapps.rc', 'not allowed')
            z.writestr('system/product/priv-app/Extra/Extra.apk', 'unrelated')
            for name, (package, _) in apps.items():
                z.writestr('system/' + name, package)
            for sub, filename in bundle.PERMISSIONS.items():
                entries = ''.join('<privapp-permissions package="' + package + '"/>' for name, (package, _)
                                  in apps.items() if name.startswith(sub + '/'))
                z.writestr(f'system/{sub}/etc/permissions/{filename}', '<permissions>' + entries +
                           '<privapp-permissions package="unrelated"/></permissions>')
        with mock.patch.object(bundle, '_release', return_value=archive), mock.patch.object(bundle, 'APKS', apps), \
                mock.patch('image_builder.read_apk_manifest', side_effect=lambda f, _: f.read()), \
                mock.patch('gms_image.manifest_package', side_effect=lambda raw: raw.decode()):
            bundle.add_layer(self.root, part)
        layer = part / 'gms'
        files = [path for path in layer.rglob('*') if path.is_file()]
        self.assertEqual(len(files), 7)
        self.assertEqual({str(p.relative_to(layer)) for p in files if p.suffix == '.apk'},
                         set(apps) | {'product/overlay/KiloraySafetyCenter.apk'})
        overlay = layer / 'product/overlay/KiloraySafetyCenter.apk'
        self.assertEqual(digest(overlay.read_bytes()), bundle.OVERLAY_HASH)
        with ZipFile(overlay) as apk:
            self.assertFalse(any(name.endswith(('.dex', '.so')) for name in apk.namelist()))
            xml = apk.read('res/raw-v36/safety_center_config.xml')
            self.assertEqual(xml.count(b'id="AdvancedProtection"'), 1)
            self.assertIn(b'packageName="com.google.android.gms"', xml)
            self.assertIn(b'id="AndroidWorkPolicyInfo"', xml)
        self.assertFalse((self.root / 'escape').exists())
        self.assertTrue(all(p.stat().st_mode & 0o777 == 0o644 for p in files))
        for f in layer.rglob('*.xml'):
            self.assertNotIn('unrelated', f.read_text())
        self.assertEqual(dockerfile.read_text().count('COPY'), 1)

    def test_multi_version_gms_validation_and_extraction(self):
        for ver in (8, 9, 10, 11, 12, 13, 14, 15):
            tag = '8.1.0-latest' if ver == 8 else f'{ver}.0.0-latest'
            bundle.validate_request(dict(include_gms=True, require_gms=True, android=ver,
                                         architecture='arm64', base=f'redroid/redroid:{tag}'))
        part = self.root / 'ctx14'
        part.mkdir()
        dockerfile = part / 'Dockerfile'
        dockerfile.write_text('FROM redroid/redroid:14.0.0_64only-latest\n')
        cache = self.root / 'gms-cache'
        cache.mkdir()
        archive = cache / 'MindTheGapps-14-arm64.zip'
        with ZipFile(archive, 'w') as z:
            z.writestr('system/product/priv-app/GmsCore/GmsCore.apk', b'com.google.android.gms')
            z.writestr('system/product/priv-app/Phonesky/Phonesky.apk', b'com.android.vending')
            z.writestr('system/system_ext/priv-app/GSF/GSF.apk', b'com.google.android.gsf')
            z.writestr('system/product/etc/permissions/privapp-permissions-google.xml',
                       '<permissions><privapp-permissions package="com.google.android.gms"/>'
                       '<privapp-permissions package="com.android.vending"/>'
                       '<privapp-permissions package="com.google.android.gsf"/></permissions>')
        with mock.patch('image_builder.read_apk_manifest', side_effect=lambda f, _: f.read()), \
                mock.patch('gms_image.manifest_package', side_effect=lambda raw: raw.decode()):
            bundle.add_layer(self.root, part, arch='arm64', android=14)
        self.assertTrue((part / 'gms/product/priv-app/GmsCore/GmsCore.apk').is_file())
        self.assertTrue((part / 'gms/product/etc/permissions/privapp-permissions-kiloray-gms.xml').is_file())
        self.assertIn('COPY --link ["gms/", "/system/"]', dockerfile.read_text())
