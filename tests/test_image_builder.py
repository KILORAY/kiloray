"""Offline build tests. The Docker double reads generated context files, never opens a socket."""
import io
import json
from pathlib import Path
import re
import struct
import tempfile
import unittest
import zipfile

import digitalis
import gms_bundle
from engine import Fault, Platform
from image_defaults import LABEL
from image_profiles import selectable_profile
from test_x86_arm_translation import checked_profile


class BuildDouble:
    def __init__(self):
        self.calls = []
        self.base = 'example/android:16'
        self.initial = {'Id': 'sha256:' + '1' * 64, 'Architecture': 'arm64', 'Os': 'linux',
                        'Config': {}, 'RootFS': {'Layers': ['base-layer']}}
        self.images = {self.base: self.initial}
        self.after_build = lambda info: None
        self.target_error = None

    def run(self, args, timeout=25):
        self.calls.append(args)
        if args[:2] == ['image', 'inspect']:
            if args[2] not in self.images:
                if self.target_error:
                    raise self.target_error
                raise Fault('Docker: Error response from daemon: No such image: ' + args[2], 502)
            return json.dumps([self.images[args[2]]])
        if args[0] == 'build':
            context = Path(args[-1])
            self.files = {p.name for p in context.iterdir()}
            self.modes = {p.name: p.stat().st_mode & 0o777 for p in context.glob('asset-*')}
            self.dockerfile = (context / 'Dockerfile').read_text()
            label = re.search('LABEL app.kiloray.defaults="(.*)"', self.dockerfile)[1]
            image_id = 'sha256:' + '2' * 64
            info = dict(self.initial, Id=image_id, Config={'Labels': {LABEL: label}},
                        RootFS={'Layers': [*self.initial['RootFS']['Layers'], 'new-layer']})
            self.images[image_id] = info
            Path(args[args.index('--iidfile') + 1]).write_text(image_id)
            self.after_build(info)
            return ''
        if args[:2] == ['image', 'tag']:
            if args[3] in self.images:
                raise AssertionError('Unexpected tag overwrite')
            self.images[args[3]] = self.images[args[2]]
            return ''
        raise AssertionError(args)


class CustomImageBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.docker = BuildDouble()
        self.app = Platform(tmp.name, self.docker)
        self.addCleanup(self.app.db.close)
        self.base = dict(reference=self.docker.base, architecture='arm64', android='16', validated=True)
        self.app._write_profiles({'base': self.base})
        self.kit = self.app.root / 'image-builds' / 'recipe-abcdef12'
        self.kit.mkdir(parents=True)
        self.recipe = dict(version=1, base=self.docker.base, android=16, architecture='arm64',
                           tag='kiloray/studio:v1', assets=[])

    def add_file(self, kind, name, contents, **options):
        index = len(self.recipe['assets'])
        path = self.kit / f'asset-{index}'
        path.write_bytes(contents)
        self.recipe['assets'].append(dict(slot=index, kind=kind, name=name, **options))
        return path

    def build(self, **options):
        (self.kit / 'kiloray.json').write_text(json.dumps({**self.recipe, **options}))
        return self.app.build_image_recipe(str(self.kit))

    def digitalis_parent(self, **options):
        self.docker.initial['Architecture'] = 'amd64'
        self.docker.initial['RootFS']['Layers'] = [digitalis.BASE_LAYER, 'system', 'vendor']
        self.base = dict(checked_profile('digitalis', image_id=self.docker.initial['Id']),
                         reference=self.docker.base, gpu='host', gpu_node='/dev/dri/renderD129',
                         overlay_sha256=digitalis.OVERLAY_SHA256)
        self.base.update(options)
        self.app._write_profiles({'base': self.base})

    def test_digitalis_recipe_keeps_runtime_mounts_but_requires_fresh_probe(self):
        self.digitalis_parent()
        result = self.build(architecture='amd64', locale='zh-CN')
        self.assertEqual(result['overlay_sha256'], digitalis.OVERLAY_SHA256)
        self.assertEqual(result['gpu_node'], '/dev/dri/renderD129')
        self.assertEqual(result['arm_translation'], 'digitalis')
        self.assertNotIn('arm_translation_check', result)
        self.assertFalse(result['validated'])
        self.assertFalse(selectable_profile(result))
        self.assertNotIn('gms_check', result)

    def test_digitalis_recipe_does_not_trust_unmatched_overlay_layers_or_gpu_paths(self):
        cases = [('wrong', digitalis.BASE_LAYER), (digitalis.OVERLAY_SHA256, 'other')]
        for index, (digest, layer) in enumerate(cases):
            with self.subTest(layer=layer):
                self.digitalis_parent(overlay_sha256=digest)
                self.docker.initial['RootFS']['Layers'][0] = layer
                result = self.build(architecture='amd64', tag=f'kiloray/test:v{index}')
                self.assertNotIn('overlay_sha256', result)
                self.assertNotIn('gpu_node', result)
        self.digitalis_parent(gpu_node='/dev/dri/renderD129/other')
        result = self.build(architecture='amd64')
        self.assertNotIn('gpu_node', result)
        self.assertEqual(result['overlay_sha256'], digitalis.OVERLAY_SHA256)

    def test_matching_overlay_cannot_replace_jni_or_gms_evidence(self):
        self.digitalis_parent()
        self.base['arm_translation_check']['image_id'] = 'sha256:' + '9' * 64
        self.app._write_profiles({'base': self.base})
        with self.assertRaisesRegex(Fault, '基础镜像'):
            self.build(architecture='amd64')
        self.assertFalse(self.docker.calls)
        self.digitalis_parent(gms_bundle={'release': gms_bundle.X86_RELEASE},
                              gms_check={'complete': True, 'missing': [], 'image_id': 'sha256:' + '9' * 64})
        result = self.build(architecture='amd64')
        self.assertNotIn('gms_bundle', result)
        self.assertNotIn('gms_check', result)
        self.assertNotIn('gms_system_apks', result)

    def test_digitalis_gms_derivative_rechecks_new_image_before_preserving_packages(self):
        from gms_image import check_catalog_image
        from test_gms_image import Images
        self.app.docker = self.docker = Images()
        bundle = dict(release=gms_bundle.X86_RELEASE, sha256=gms_bundle.X86_SHA256,
                      safety_center_sha256=gms_bundle.OVERLAY_HASH,
                      clients=gms_bundle.CLIENT_RELEASE, clients_sha256=gms_bundle.CLIENT_SHA256)
        self.digitalis_parent(imported=True, gms_bundle=bundle)
        self.docker.initial['RootFS']['Layers'].append('gms')
        parent = check_catalog_image(self.app, dict(name='base', reference=self.docker.base))
        self.docker.calls.clear()
        result = self.build(architecture='amd64', timezone='Asia/Shanghai')
        self.assertEqual(result['gms_bundle'], bundle)
        self.assertEqual(result['overlay_sha256'], digitalis.OVERLAY_SHA256)
        self.assertEqual(result['gpu_node'], '/dev/dri/renderD129')
        self.assertNotEqual(result['image_id'], parent['image_id'])
        self.assertEqual(result['gms_check'], dict(parent, image_id=result['image_id']))
        self.assertEqual(result['gms_system_apks']['image_id'], result['image_id'])
        self.assertEqual([a[-1] for a in self.docker.calls if a[0] == 'create'], [result['image_id']])
        self.assertFalse(selectable_profile(result))
        self.assertNotIn('arm_translation_check', result)

    def test_pending_translation_cannot_be_used_as_a_recipe_base(self):
        base = dict(checked_profile('digitalis'), reference=self.docker.base)
        del base['arm_translation_check']
        self.app._write_profiles({'base': base})
        self.add_file('wallpaper', 'test.png', b'\x89PNG\r\n\x1a\n')
        with self.assertRaisesRegex(Fault, '基础镜像'):
            self.build(architecture='amd64')
        self.assertFalse(self.docker.calls)

    def test_registers_new_profile_and_preserves_real_base(self):
        self.base = dict(checked_profile('ndk', image_id=self.docker.initial['Id']), reference=self.docker.base)
        self.app._write_profiles({'base': self.base})
        self.docker.initial['Architecture'] = 'amd64'
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as out:
            out.writestr('AndroidManifest.xml', struct.pack('<II', 0x80003, 8))
        self.add_file('apk', 'App.apk', archive.getvalue())
        self.add_file('wallpaper', 'test.png', b'\x89PNG\r\n\x1a\n')
        self.add_file('overlay', 'test-service', b'test', target='/vendor/bin/test-service', executable=True)
        receipt = self.build(locale='zh-CN', timezone='Asia/Shanghai', architecture='amd64')
        self.assertEqual(receipt['name'], 'kiloray-studio-v1')
        self.assertEqual(receipt['architecture'], 'x86_64')
        self.assertEqual(receipt['arm_translation'], 'ndk')
        self.assertTrue(receipt['imported'])
        self.assertFalse(receipt['validated'])
        self.assertNotIn('arm_translation_check', receipt)
        self.assertEqual(receipt['kiloray_defaults'], dict(
            version=1, android=16, wallpaper=True, timezone='Asia/Shanghai', locale='zh', country='CN'))
        profiles = self.app.profiles()
        self.assertEqual(profiles['base'], self.base)
        self.assertEqual(profiles[receipt['name']]['image_id'], self.docker.images[receipt['reference']]['Id'])
        self.assertEqual(self.docker.files, {'Dockerfile', 'asset-0', 'asset-1', 'asset-2'})
        self.assertIn('FROM example/android:16\n', self.docker.dockerfile)
        self.assertIn('/system/app/Kiloray', self.docker.dockerfile)
        self.assertIn('/system/etc/kiloray/wallpaper', self.docker.dockerfile)
        self.assertIn('COPY --link ["asset-2", "/vendor/bin/test-service"]', self.docker.dockerfile)
        self.assertNotIn('--chmod', self.docker.dockerfile)
        self.assertEqual(self.docker.modes, {'asset-0': 0o644, 'asset-1': 0o644, 'asset-2': 0o755})
        self.assertNotIn('RUN ', self.docker.dockerfile)
        args = next(a for a in self.docker.calls if a[0] == 'build')
        self.assertIn('--network=none', args)
        self.assertIn('--pull=false', args)
        self.assertIn('linux/amd64', args)
        self.assertFalse(Path(args[-1]).exists())
        with self.assertRaises(Fault):
            self.build(architecture='amd64')
        self.assertEqual(sum(a[0] == 'build' for a in self.docker.calls), 1)

    def test_declines_invalid_kit_paths_and_client_instructions(self):
        for path in (self.app.root, self.app.root / 'image-builds', '/tmp', self.kit / 'sub', 'recipe-a'):
            with self.subTest(path=path), self.assertRaises(Fault):
                self.app.build_image_recipe(path)
        (self.kit / 'Dockerfile').write_text('untrusted')
        with self.assertRaises(Fault):
            self.build()
        (self.kit / 'Dockerfile').unlink()
        link = self.kit.parent / 'recipe-another'
        link.symlink_to(self.kit)
        with self.assertRaises(Fault):
            self.app.build_image_recipe(link)
        asset = self.add_file('wallpaper', 'test.jpg', b'\xff\xd8\xff')
        asset.unlink()
        asset.symlink_to(self.kit / 'kiloray.json')
        with self.assertRaises(Fault):
            self.build()
        self.assertFalse(self.docker.calls)

    def test_invalid_presets_and_base_never_build(self):
        for options in ({'launcher': 'invalid'}, {'locale': 'en-US', 'country': 'FR'}, {'timezone': 'INVALID'},
                        {'tag': 'kiloray/studio'}, {'tag': 'kiloray/studio:v1\nRUN test'}, {'base': 'other/base:1'},
                        {'architecture': 'amd64'}, {'android': 14}, {'android': True}, {'version': True},
                        {'extra': 'unsupported'}, {'tag': self.docker.base}, {'base': '../relative'}):
            with self.subTest(options=options), self.assertRaises(Fault):
                self.build(**options)
        self.assertFalse(self.docker.calls)

    def test_no_unapproved_or_conflicting_targets(self):
        self.add_file('overlay', 'test', b'test', target='/vendor/bin/service', executable=True)
        self.add_file('overlay', 'test2', b'other', target='unused', executable=False)
        for path in ('/vendor/bin/service', '/vendor/bin/service/path', '/system/bin/../../test',
                     '/vendor/bin/thing\nRUN test', '/system/etc/kiloray/override.xml', '/data/test', '/etc/passwd'):
            self.recipe['assets'][-1]['target'] = path
            with self.subTest(path=path), self.assertRaises(Fault):
                self.build()
        self.assertFalse(self.docker.calls)

    def test_rejects_misnamed_content_and_invalid_slots(self):
        self.add_file('apk', 'test.apk', b'not an apk')
        with self.assertRaises(Fault):
            self.build()
        self.recipe['assets'][0].update(kind='wallpaper', name='test.jpg')
        with self.assertRaises(Fault):
            self.build()
        self.recipe['assets'][0].update(kind='overlay', slot=1, target='/system/bin/a', executable=True)
        with self.assertRaises(Fault):
            self.build()
        self.assertFalse(self.docker.calls)

    def test_refuses_docker_alias_and_non_missing_failure(self):
        self.docker.images['docker.io/example/android:16'] = self.docker.initial
        with self.assertRaises(Fault):
            self.build(tag='docker.io/example/android:16')
        self.docker.target_error = Fault('Docker inspection unavailable', 502)
        with self.assertRaises(Fault):
            self.build()
        self.docker.initial['Config'] = {'OnBuild': ['unsupported']}
        with self.assertRaises(Fault):
            self.build()
        self.assertFalse(any(a[0] == 'build' for a in self.docker.calls))

    def test_mismatches_or_races_do_not_publish(self):
        for change in ('base', 'label', 'layers', 'existing-tag', 'arch'):
            self.docker = self.app.docker = BuildDouble()
            def update(image):
                if change == 'base':
                    self.docker.initial['Id'] = 'sha256:' + '3' * 64
                if change == 'label':
                    image['Config']['Labels'].clear()
                if change == 'layers':
                    image['RootFS']['Layers'] = ['unrelated']
                if change == 'existing-tag':
                    self.docker.images[self.recipe['tag']] = self.docker.initial
                if change == 'arch':
                    image['Architecture'] = 'amd64'
            self.docker.after_build = update
            with self.subTest(change=change), self.assertRaises(Fault):
                self.build()
            self.assertFalse(any(a[:2] == ['image', 'tag'] for a in self.docker.calls))
            self.assertEqual(self.app.profiles(), {'base': self.base})

    def test_shared_lock_refuses_simultaneous_import_and_build(self):
        with self.app.image_operation(), self.assertRaises(Fault) as result:
            self.build()
        self.assertEqual(result.exception.code, 409)
        self.assertFalse(self.docker.calls)
