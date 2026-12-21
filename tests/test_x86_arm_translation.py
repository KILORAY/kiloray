import importlib.util
import json
import pathlib
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import zipfile
import hashlib
import unittest
from engine import Platform, Fault
from image_profiles import ARM64_PROBE_SHA256, ARM_TRANSLATION_LIBRARIES
from cert_api import CertAPI


def load_script(script):
    spec = importlib.util.spec_from_file_location(script.replace('-', '_'), pathlib.Path(__file__).resolve().parents[1] / 'tools' / (script + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def elf(word_size, machine):
    return (b'\x7fELF' + bytes([word_size, 1, 1]) + b'\0' * 9 + bytes([3, 0, machine, 0])).ljust(64, b'\0')


def checked_profile(mode, android='16', image_id='sha256:' + 'a' * 64):
    """Catalog fixture only. No bridge was run by this helper."""
    return dict(reference=f'fixture/android{android}-{mode}:test', architecture='x86_64',
                android=android, gpu='guest', arm_translation=mode, validated=True,
                image_id=image_id, arm_translation_check=dict(
                    bridge=mode, bridge_library=ARM_TRANSLATION_LIBRARIES[mode],
                    guest_abi='x86_64', apk_abi='arm64-v8a', apk_sha256=ARM64_PROBE_SHA256,
                    checked_at=1700000000, jni_result_verified=True, image_id=image_id, android=android))


class FakeX86Docker:
    def __init__(self, arch='x86_64'):
        self.arch = arch
        self.calls = []
        self.containers = {}

    def info(self):
        return {'OSType': 'linux', 'Architecture': self.arch, 'NCPU': 8,
                'MemTotal': 16 * 1024**3, 'KernelVersion': '6.8.0-generic', 'OperatingSystem': 'Ubuntu 24.04'}

    def run(self, args, timeout=25):
        self.calls.append(args)
        if args[:2] == ['image', 'inspect']:
            return json.dumps([{'Id': 'sha256:' + 'a' * 64, 'Os': 'linux',
                                'Architecture': 'amd64' if self.arch == 'x86_64' else 'arm64'}])
        if args[0] == 'create':
            name = args[args.index('--name') + 1]
            labels = {}
            for i, a in enumerate(args):
                if a == '--label':
                    k, v = args[i + 1].split('=', 1)
                    labels[k] = v
            self.containers[name] = {'Id': 'cid-' + name, 'State': {'Status': 'created', 'Running': False},
                                     'Config': {'Labels': labels}}
            return 'cid-' + name
        if args[0] == 'start':
            for c in self.containers.values():
                if c['Id'] == args[1]:
                    c['State'] = {'Status': 'running', 'Running': True}
            return args[1]
        return ''

    def inspect(self, name):
        return self.containers[name]


class X86ArmTranslationTests(unittest.TestCase):
    def test_ndk_and_houdini_boot_props_injected_on_x86_host(self):
        with tempfile.TemporaryDirectory() as d:
            docker = FakeX86Docker('x86_64')
            app = Platform(d, docker, privileged=True)
            try:
                profiles = app.profiles()
                profiles['redroid16-x86-ndk'] = checked_profile('ndk')
                profiles['redroid16-x86-houdini'] = checked_profile('houdini')
                app.profiles_file.write_text(json.dumps(profiles))

                res = app.create({'image': 'redroid16-x86-ndk', 'name': 'x86-ndk-1', 'bool_start': False}, 'req-ndk-1')
                self.assertEqual(res['list'][0]['arm_translation'], 'ndk')
                create_cmd = [c for c in docker.calls if c[0] == 'create'][-1]
                self.assertIn('ro.dalvik.vm.native.bridge=libndk_translation.so', create_cmd)
                self.assertIn('ro.enable.native.bridge.exec=1', create_cmd)
                self.assertIn('ro.enable.native.bridge.exec64=1', create_cmd)
                self.assertIn('ro.product.cpu.abilist=x86_64,arm64-v8a,x86,armeabi-v7a,armeabi', create_cmd)

                res2 = app.create({'image': 'redroid16-x86-houdini', 'name': 'x86-h-1', 'bool_start': False,
                                   'properties': {'ro.product.model': 'Pixel 9 Pro'}}, 'req-h-1')
                self.assertEqual(res2['list'][0]['arm_translation'], 'houdini')
                create_cmd2 = [c for c in docker.calls if c[0] == 'create'][-1]
                self.assertIn('ro.dalvik.vm.native.bridge=libhoudini.so', create_cmd2)
                self.assertIn('ro.product.model="Pixel 9 Pro"', create_cmd2)
            finally:
                app.db.close()

    def test_arch_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            docker = FakeX86Docker('aarch64')
            app = Platform(d, docker, privileged=True)
            try:
                profiles = app.profiles()
                profiles['redroid16-x86-ndk'] = {
                    'reference': 'kiloray/android16-x86_64-ndk:test',
                    'architecture': 'x86_64', 'android': '16', 'gpu': 'guest',
                    'arm_translation': 'ndk', 'validated': True,
                }
                app.profiles_file.write_text(json.dumps(profiles))
                with self.assertRaisesRegex(Fault, 'architecture does not match'):
                    app.create({'image': 'redroid16-x86-ndk', 'name': 'bad-arch', 'bool_start': False}, 'req-bad-1')
            finally:
                app.db.close()

    def test_x86_overlay_validator_and_registration(self):
        mod = load_script('build-x86-arm-image')
        with tempfile.TemporaryDirectory() as d:
            ov = pathlib.Path(d) / 'ov'
            (ov / 'system/lib64').mkdir(parents=True)
            (ov / 'system/lib').mkdir(parents=True)
            (ov / 'system/etc/init').mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, 'missing required bridge libraries'):
                mod.validate_overlay(ov, 'ndk')
            (ov / 'system/lib64/libndk_translation.so').write_bytes(b'\x7fELF')
            (ov / 'system/lib/libndk_translation.so').write_bytes(b'\x7fELF')
            with self.assertRaisesRegex(ValueError, 'missing init script'):
                mod.validate_overlay(ov, 'ndk')
            (ov / 'system/etc/init/ndk_translation.rc').write_text('on post-fs\n')
            with self.assertRaisesRegex(ValueError, 'x86 shared object'):
                mod.validate_overlay(ov, 'ndk')
            (ov / 'system/lib64/libndk_translation.so').write_bytes(elf(2, 183))  # ARM64, wrong host ISA
            (ov / 'system/lib/libndk_translation.so').write_bytes(elf(1, 3))
            with self.assertRaisesRegex(ValueError, 'x86 shared object'):
                mod.validate_overlay(ov, 'ndk')
            (ov / 'system/lib64/libndk_translation.so').write_bytes(elf(2, 62))
            summary = mod.validate_overlay(ov, 'ndk')
            self.assertEqual(summary['bridge'], 'ndk')
            self.assertEqual(summary['file_count'], 3)
            state_dir = pathlib.Path(d) / 'state'
            state_dir.mkdir()
            args = (state_dir, 'redroid16-x86_64-ndk', 'kiloray/test:1', '16', 'ndk', summary['overlay_sha256'], 'sha256:' + '7' * 64)
            mod.register_profile(*args)
            with self.assertRaises(Fault):
                mod.register_profile(*args)
            saved = json.loads((state_dir / 'images.json').read_text())
            self.assertEqual(saved['redroid16-x86_64-ndk']['arm_translation'], 'ndk')
            self.assertEqual(saved['redroid16-x86_64-ndk']['architecture'], 'x86_64')
            self.assertEqual(saved['redroid16-x86_64-ndk']['image_id'], args[-1])
            self.assertFalse(saved['redroid16-x86_64-ndk']['validated'])

    def test_cert_store_normalizes_and_hashes_real_x509(self):
        with tempfile.TemporaryDirectory() as d:
            pem = subprocess.check_output(
                ['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-keyout', '/dev/null',
                 '-days', '1', '-nodes', '-subj', '/CN=KilorayTestCA'],
                stderr=subprocess.DEVNULL)
            class StubGw:
                android = None
                identity_file = pathlib.Path(d) / 'host-id'
            api = CertAPI(StubGw())
            rec = api.store(pem, 'test.crt')
            self.assertRegex(rec['cert_hash'], r'^[0-9a-f]{8}$')
            self.assertTrue((pathlib.Path(d) / 'certs' / (rec['cert_hash'] + '.0')).is_file())


    def test_rebuild_architecture_change_precedes_any_destructive_action(self):
        with tempfile.TemporaryDirectory() as directory:
            docker = FakeX86Docker()
            app = Platform(directory, docker, privileged=True)
            self.addCleanup(app.db.close)
            profiles = app.profiles()
            profiles['native'] = dict(reference='fixture/x86:16', architecture='amd64', android='16', gpu='guest')
            app._write_profiles(profiles)
            guest = app.create(dict(image='native', bool_start=False), 'fixture-x86')['db_id']
            docker.calls.clear()
            with self.assertRaisesRegex(Fault, 'architecture does not match'):
                app.recreate(guest, image='redroid16', wipe_data=True, start=False)
            self.assertFalse(docker.calls)
            self.assertEqual(app.row(guest)['image'], 'fixture/x86:16')

    def test_builder_uses_only_checked_content_and_registers_an_unverified_image_id(self):
        mod = load_script('build-x86-arm-image')
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            source = root / 'overlay'
            (source / 'system/etc/init').mkdir(parents=True)
            (source / 'system/etc/init/bridge.rc').write_text('on boot\n')
            for lib, bits, machine in [('lib64', 2, 62), ('lib', 1, 3)]:
                (source / 'system' / lib).mkdir()
                (source / 'system' / lib / 'libhoudini.so').write_bytes(elf(bits, machine))
            (source / '.dockerignore').write_text('system/*')
            (source / 'Dockerfile').write_text('untrusted')
            args = SimpleNamespace(base='fixture/base:16', android='16', bridge='houdini', state=root, overlay=source)
            summary = mod.validate_overlay(source, args.bridge)
            base = dict(Architecture='amd64', Os='linux', Config={}, Id='sha256:' + '1' * 64,
                        RootFS={'Layers': ['base']})
            derived = dict(base, Id='sha256:' + '2' * 64, RootFS={'Layers': ['base', 'overlay']},
                           Config={'Labels': {'kiloray.x86-arm-bridge': 'houdini'}})
            images = {args.base: base}
            docker = FakeX86Docker()

            def run(command, timeout=25):
                if command[:2] == ['image', 'inspect']:
                    if command[2] not in images:
                        raise Fault('No such image: ' + command[2], 502)
                    return json.dumps([images[command[2]]])
                if command[0] == 'build':
                    context = pathlib.Path(command[-1])
                    self.assertEqual({f.name for f in context.iterdir()}, {'system', 'Dockerfile'})
                    self.assertIn('COPY system/', (context / 'Dockerfile').read_text())
                    for lib in ('lib', 'lib64'):
                        self.assertEqual((context / 'system' / lib / 'libnb.so').readlink(),
                                         pathlib.Path('libhoudini.so'))
                    self.assertIn('linux/amd64', command)
                    self.assertIn('--network=none', command)
                    self.assertIn('BRIDGE=houdini', command)
                    pathlib.Path(command[command.index('--iidfile') + 1]).write_text(derived['Id'])
                    images[derived['Id']] = derived
                    return ''
                self.assertEqual(command[:2], ['image', 'tag'])
                self.assertNotIn(command[3], images)
                images[command[3]] = images[command[2]]
                return ''

            docker.run = run
            receipt = mod.build(docker, args, summary)
            catalog = json.loads((root / 'images.json').read_text())
            self.assertEqual(catalog[receipt['profile']]['image_id'], derived['Id'])
            self.assertFalse(catalog[receipt['profile']]['validated'])
            with self.assertRaises(Fault):
                mod.build(docker, args, summary)

    def test_no_stale_architecture_registration_after_local_retag(self):
        with tempfile.TemporaryDirectory() as directory:
            docker = FakeX86Docker()
            app = Platform(directory, docker, privileged=True)
            self.addCleanup(app.db.close)
            app._write_profiles({'x86': dict(reference='fixture/x86:16', architecture='amd64',
                                             android='16', gpu='guest')})
            with patch.object(docker, 'run', return_value=json.dumps([dict(
                    Id='sha256:' + 'e' * 64, Architecture='arm64', Os='linux')])):
                with self.assertRaisesRegex(Fault, '架构'):
                    app.create(dict(image='x86', bool_start=False), 'fixture-wrong-arch')
            self.assertFalse(docker.containers)


class TranslationProbeTests(unittest.TestCase):
    """The APK is real, Docker and ART are test doubles."""
    def setUp(self):
        self.module = load_script('verify-x86-translation')
        self.docker = FakeX86Docker()
        self.cid = '4' * 64
        self.bridge = 'ndk'
        self.pid = '521'
        self.answer = 'jni 1234567 ' + str(((1234567 ^ 0x5a171958) * 1664525 + 1013904223) & 0x7fffffff)
        self.image = 'sha256:' + 'a' * 64
        self.profile = dict(reference='fixture/test:16', architecture='amd64', android='16', image_id=self.image,
                            arm_translation=self.bridge, validated=False)
        self.maps = '... /system/lib64/libndk_translation.so'
        self.calls = []
        self.rootdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.rootdir.cleanup)
        self.root = pathlib.Path(self.rootdir.name)
        self.catalog = self.root / 'images.json'
        self.catalog.write_text(json.dumps({'sample': self.profile}))
        self.tmp = self.root / 'meminfo'
        self.tmp.write_text('MemAvailable: 4999999 kB\n')
        self.docker.run = self.run_command

    def run_command(self, args, timeout=25):
        self.calls.append(args)
        op = args[0]
        if op == 'image':
            return json.dumps([dict(Architecture='amd64', Os='linux', Id=self.image)])
        if op == 'create':
            self.assertIn('--network=none', args)
            self.assertNotIn('--publish', args)
            self.assertNotIn('--mount', args)
            self.assertIn('ro.dalvik.vm.native.bridge=libndk_translation.so', args)
            return self.cid
        if op == 'start' or op == 'rm':
            self.assertEqual(args[-1], self.cid)
            return self.cid
        self.assertEqual(args[:2], ['exec', self.cid])
        cmd = args[2].split('/')[-1]
        if cmd == 'getprop':
            return {'sys.boot_completed': '1', 'ro.product.cpu.abilist': 'x86_64,arm64-v8a,x86',
                    'ro.build.version.sdk': '36'}[args[3]]
        if cmd == 'uname':
            return 'x86_64'
        if cmd == 'am':
            self.assertEqual(args[-1], '1234567')
            return 'Status: ok'
        if cmd == 'dumpsys':
            return '  primaryCpuAbi=arm64-v8a\n'
        if cmd == 'logcat':
            self.assertIn('--pid=' + self.pid, args)
            return self.answer
        if cmd == 'cat':
            self.assertEqual(args[-1], '/proc/' + self.pid + '/maps')
            return self.maps
        if cmd in ('pidof', 'sh'):
            return self.pid
        raise AssertionError(args)

    def verify(self):
        with patch.object(self.module, 'install') as install, patch.object(self.module, 'MEMINFO', self.tmp), \
                patch.object(self.module.secrets, 'randbelow', return_value=1234567), \
                patch.object(self.module.time, 'monotonic', side_effect=[0, 1, 2, 3, 25]), \
                patch.object(self.module.time, 'sleep'):
            receipt = self.module.verify(self.docker, self.root, 'sample')
            install.assert_called_once_with(self.docker, self.cid, self.module.PROBE.read_bytes())
            return receipt

    def test_real_probe_contains_only_one_arm64_elf_and_no_fallback(self):
        self.assertEqual(hashlib.sha256(self.module.PROBE.read_bytes()).hexdigest(), self.module.PROBE_SHA256)
        with zipfile.ZipFile(self.module.PROBE) as apk:
            shared = [p for p in apk.namelist() if p.startswith('lib/')]
            self.assertEqual(shared, ['lib/arm64-v8a/libarmprobe.so'])
            data = apk.read(shared[0])
            self.assertEqual(data[:7], b'\x7fELF\x02\x01\x01')
            self.assertEqual(data[16:20], bytes([3, 0, 183, 0]))
            self.assertIn(b'Java_app_kiloray_armprobe_MainActivity_compute', data)
            self.assertIn('classes.dex', apk.namelist())

    def test_requires_jni_answer_and_mapped_translation_library(self):
        for bad_log, bad_maps in [('jni 1234567 0', self.maps), (self.answer, '... /lib/other.so')]:
            self.answer, self.maps = bad_log, bad_maps
            with self.assertRaises(RuntimeError):
                self.verify()
            self.assertEqual(self.calls[-1], ['rm', '--force', '--volumes', self.cid])
            self.assertEqual(json.loads(self.catalog.read_text())['sample'], self.profile)

    def test_receipt_only_published_for_matching_previously_pinned_image(self):
        receipt = self.verify()
        self.assertEqual(receipt['image_id'], self.image)
        self.assertTrue(receipt['jni_result_verified'])
        self.assertEqual(receipt['apk_abi'], 'arm64-v8a')
        updated = json.loads(self.catalog.read_text())['sample']
        self.assertTrue(updated['validated'])
        self.assertEqual(updated['arm_translation_check'], receipt)

    def test_mismatched_host_or_retagging_cannot_create_probe(self):
        self.docker.arch = 'aarch64'
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertFalse(self.calls)
        self.docker.arch = 'amd64'
        self.image = 'sha256:' + 'b' * 64
        with self.assertRaises(RuntimeError):
            self.verify()
        self.assertEqual([c[0] for c in self.calls], ['image'])


if __name__ == '__main__':
    unittest.main()
